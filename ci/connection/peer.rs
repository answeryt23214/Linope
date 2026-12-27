//! Non-Node peer using the same stdin bootstrap and JSON-RPC transport.
use std::{env,fs,io::{BufReader,BufRead,Read,Write},net::TcpStream};
fn main(){
 let mut args=env::args().skip(1).collect::<Vec<_>>();
 let proof=args.pop().unwrap();
 let mut text=String::new();
 std::io::stdin().read_to_string(&mut text).unwrap();
 let epoch=field(&text,"epoch");
 let credential=field(&text,"credential");
 let port:u16=text.split("\"port\":").nth(1).unwrap().split([',','}']).next().unwrap().parse().unwrap();
 let mut stream=TcpStream::connect(("127.0.0.1",port)).unwrap();
 let mut reader=BufReader::new(stream.try_clone().unwrap());
 writeln!(stream,"{{\"jsonrpc\":\"2.0\",\"id\":1,\"kernel_epoch\":{epoch:?},\"method\":\"hello\",\"params\":{{\"protocol\":2,\"role\":\"capability\",\"credential\":{credential:?}}}}}").unwrap();
 let mut reply=String::new();
 reader.read_line(&mut reply).unwrap();
 assert!(reply.contains("connection_id"));
 writeln!(stream,"{{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"kernel.ping\",\"params\":{{}}}}").unwrap();
 reply.clear();
 reader.read_line(&mut reply).unwrap();
 assert!(reply.contains("pong"));
 fs::write(proof,args.join("\n")).unwrap();
}
fn field(json: &str, key: &str) -> String {
    let pattern = format!("\"{key}\":\"");
    let start = json.find(&pattern).expect(key) + pattern.len();
    let end = json[start..].find('"').expect("end");
    json[start..start + end].to_string()
}
