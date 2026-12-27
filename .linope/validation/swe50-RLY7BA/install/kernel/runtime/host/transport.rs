//! Local JSON-RPC transport. Only the host opens sockets and authenticates peers.
use crate::{
    KernelError, Result,
    communication::channel::Channel,
    file_system::message::{FileMessage, decode_message},
    resource::lease::random_hex,
};
use hmac::{Hmac, Mac};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    collections::BTreeMap,
    io::{BufRead, BufReader, Read, Write},
    net::{Shutdown, TcpListener, TcpStream},
    path::Path,
    sync::{Arc, mpsc},
    thread,
    time::Duration,
};

const MAX_FRAME: u64 = 64 * 1024 * 1024;
pub(super) fn key(workspace: &Path, provision: bool) -> Result<String> {
    // Long-lived workspace configuration. No endpoint, session or startup state.
    let path = workspace.join(".linope/access.key");
    if provision && !path.exists() {
        let mut options = std::fs::OpenOptions::new();
        options.write(true).create_new(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            options.mode(0o600);
        }
        options.open(&path)?.write_all(random_hex(32).as_bytes())?;
    }
    let key = std::fs::read_to_string(path)
        .map_err(|_| KernelError::runtime("The workspace kernel is not running"))?;
    if key.len() != 64 || !key.bytes().all(|c| c.is_ascii_hexdigit()) {
        return Err(KernelError::permission("Invalid workspace key"));
    }
    Ok(key)
}
pub(super) fn ports(key: &str) -> std::ops::Range<u16> {
    let hash = Sha256::digest(key.as_bytes());
    let first = 18000 + u16::from_be_bytes([hash[0], hash[1]]) % 28000;
    first..first + 8
}
pub(super) fn proof(key: &str, side: &str, nonce: &str, epoch: &str) -> String {
    let mut mac = Hmac::<Sha256>::new_from_slice(key.as_bytes()).expect("HMAC key");
    mac.update(format!("{side}/{nonce}/{epoch}").as_bytes());
    format!("{:x}", mac.finalize().into_bytes())
}
pub(super) fn receive(reader: &mut BufReader<TcpStream>) -> Result<FileMessage> {
    let mut frame = String::new();
    reader.take(MAX_FRAME).read_line(&mut frame)?;
    if !frame.ends_with('\n') {
        return Err(KernelError::runtime("Connection closed or frame too large"));
    }
    let message = decode_message(&frame)?;
    message.validate_envelope()?;
    Ok(message)
}
pub(super) fn send(stream: &mut TcpStream, msg: &FileMessage) -> Result<()> {
    let mut bytes = serde_json::to_vec(msg)?;
    bytes.push(b'\n');
    stream.write_all(&bytes)?;
    Ok(())
}

pub(crate) enum Event {
    Open(FileMessage, Peer, mpsc::Sender<String>),
    Message(String, FileMessage),
    Closed(String),
}
#[derive(Clone)]
pub(crate) struct Peer {
    tx: mpsc::SyncSender<FileMessage>,
    socket: Option<Arc<TcpStream>>,
    epoch: String,
}
impl Peer {
    pub(crate) fn post(&self, msg: FileMessage) -> Result<()> {
        self.tx.try_send(msg).map_err(|_| {
            if let Some(socket) = &self.socket {
                let _ = socket.shutdown(Shutdown::Both);
            }
            KernelError::runtime("Connection closed or saturated")
        })
    }
}
impl Channel for Peer {
    fn send(&mut self, _: &str, body: Value, sender: &str) -> Result<String> {
        let id = body["call_id"]
            .as_str()
            .ok_or_else(|| KernelError::value("Missing call id"))?
            .to_string();
        let method = body["method"].as_str().unwrap_or("tool").to_owned();
        let mut request = FileMessage::request(json!(id), &method, body);
        request.instance_id = sender.into();
        request.request_id = id.clone();
        request.kernel_epoch = self.epoch.clone();
        self.post(request)?;
        Ok(id)
    }
    fn receive(&mut self, _: &str, _: u64) -> Result<Vec<Value>> {
        Err(KernelError::runtime(
            "Replies are delivered through the session",
        ))
    }
    fn close(&mut self) -> Result<()> {
        if let Some(socket) = &self.socket {
            socket.shutdown(Shutdown::Both)?;
        }
        Ok(())
    }
}

pub(crate) struct Transport {
    listener: TcpListener,
    incoming: mpsc::Receiver<Event>,
    events: mpsc::SyncSender<Event>,
    pub peers: BTreeMap<String, Peer>,
    key: Arc<String>,
    epoch: String,
    #[cfg(test)]
    pub test_replies: BTreeMap<String, mpsc::Receiver<FileMessage>>,
}
impl Transport {
    pub fn open(workspace: &Path, epoch: &str) -> Result<Self> {
        let key = key(workspace, true)?;
        let listener = ports(&key)
            .find_map(|port| TcpListener::bind(("127.0.0.1", port)).ok())
            .ok_or_else(|| KernelError::runtime("No available workspace endpoint"))?;
        listener.set_nonblocking(true)?;
        let (events, incoming) = mpsc::sync_channel(256);
        Ok(Self {
            listener,
            incoming,
            events,
            peers: Default::default(),
            key: Arc::new(key),
            epoch: epoch.into(),
            #[cfg(test)]
            test_replies: Default::default(),
        })
    }
    pub fn port(&self) -> Result<u16> {
        Ok(self.listener.local_addr()?.port())
    }
    pub fn accept(&self) {
        for _ in 0..8 {
            let Ok((stream, _)) = self.listener.accept() else {
                break;
            };
            if std::sync::Arc::strong_count(&self.key) > 128 {
                continue;
            }
            let (tx, key, epoch) = (self.events.clone(), self.key.clone(), self.epoch.clone());
            let _ = thread::Builder::new()
                .name("session-reader".into())
                .spawn(move || {
                    let _ = read_peer(stream, tx, key, epoch);
                });
        }
    }
    pub fn next(&self) -> Option<Event> {
        self.incoming.try_recv().ok()
    }
    pub fn post(&self, id: &str, message: FileMessage) -> Result<()> {
        self.peers
            .get(id)
            .ok_or_else(|| KernelError::runtime("Unknown connection"))?
            .post(message)
    }
    #[cfg(test)]
    pub fn attach_test(&mut self, id: &str) {
        let (tx, rx) = mpsc::sync_channel(128);
        self.peers.insert(
            id.to_owned(),
            Peer {
                tx,
                epoch: self.epoch.clone(),
                socket: None,
            },
        );
        self.test_replies.insert(id.into(), rx);
    }
}
fn read_peer(
    mut stream: TcpStream,
    events: mpsc::SyncSender<Event>,
    key: Arc<String>,
    epoch: String,
) -> Result<()> {
    stream.set_nonblocking(false)?;
    stream.set_nodelay(true)?;
    stream.set_read_timeout(Some(Duration::from_secs(5)))?;
    stream.set_write_timeout(Some(Duration::from_secs(5)))?;
    let mut reader = BufReader::new(stream.try_clone()?);
    let mut hello = receive(&mut reader)?;
    if hello.method.as_deref() != Some("hello") {
        return Err(KernelError::permission("Expected hello"));
    }
    if hello.params["role"] == "admin" {
        let client = hello.params["nonce"]
            .as_str()
            .filter(|n| n.len() == 32 && n.bytes().all(|b| b.is_ascii_hexdigit()))
            .ok_or_else(|| KernelError::permission("Invalid nonce"))?;
        let nonce = format!("{client}{}", random_hex(16));
        send(
            &mut stream,
            &FileMessage::request(
                Value::Null,
                "challenge",
                json!({"epoch":epoch,"nonce":nonce,"proof":proof(&key,"server",&nonce,&epoch)}),
            ),
        )?;
        hello = receive(&mut reader)?;
        if hello.params["role"] != "admin"
            || hello.params["credential"] != proof(&key, "client", &nonce, &epoch)
        {
            send(
                &mut stream,
                &FileMessage::failure(hello.id, -32001, "Invalid administrator proof"),
            )?;
            return Ok(());
        }
        hello.params["credential"] = Value::String(proof(&key, "session", "", &epoch));
    } else if hello.kernel_epoch != epoch {
        send(
            &mut stream,
            &FileMessage::failure(hello.id, -32001, "Kernel epoch mismatch"),
        )?;
        return Ok(());
    }
    let (tx, rx) = mpsc::sync_channel(96);
    let (bound, id) = mpsc::channel();
    let peer = Peer {
        tx,
        epoch,
        socket: Some(Arc::new(stream.try_clone()?)),
    };
    thread::Builder::new()
        .name("session-writer".into())
        .spawn(move || {
            for msg in rx {
                if send(&mut stream, &msg).is_err() {
                    break;
                }
            }
            let _ = stream.shutdown(Shutdown::Both);
        })?;
    if events.send(Event::Open(hello, peer, bound)).is_err() {
        return Ok(());
    }
    let Ok(id) = id.recv() else { return Ok(()) };
    reader.get_ref().set_read_timeout(None)?;
    while let Ok(message) = receive(&mut reader) {
        if events.send(Event::Message(id.clone(), message)).is_err() {
            return Ok(());
        }
    }
    let _ = events.send(Event::Closed(id));
    Ok(())
}
impl Transport {
    pub fn admin_proof(&self) -> String {
        proof(&self.key, "session", "", &self.epoch)
    }
}
