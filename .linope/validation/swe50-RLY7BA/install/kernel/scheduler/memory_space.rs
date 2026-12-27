use crate::resource::definition::ResourceGrant;
use crate::{KernelError, Result};
use serde::{Deserialize, Serialize};

pub const CLASSES: [&str; 4] = ["system", "message", "task", "artifact"];
pub fn outside() -> KernelError {
    KernelError::permission("This range is outside this process's address space")
}

#[derive(Debug, Clone, Serialize)]
pub struct MemoryPointer {
    pub scope: String,
    pub resource_id: String,
    pub classes: Vec<String>,
    pub handle: String,
}
#[derive(Debug, Clone)]
pub struct PointerSpace {
    pub pid: String,
    pub pointers: Vec<MemoryPointer>,
}
impl PointerSpace {
    pub fn from_grants(pid: &str, grants: &[ResourceGrant]) -> Result<Self> {
        let mut pointers = Vec::new();
        for grant in grants.iter().filter(|grant| grant.kind == "memory") {
            pointers.push(MemoryPointer {
                scope: grant
                    .identity()
                    .get("scope")
                    .and_then(|value| value.as_str())
                    .unwrap_or("")
                    .into(),
                resource_id: grant.resource_id.clone(),
                classes: classes_of(grant)?,
                handle: grant.handle.clone(),
            });
        }
        Ok(Self {
            pid: pid.into(),
            pointers,
        })
    }
    pub fn own(&self) -> Option<&MemoryPointer> {
        self.pointers.first()
    }
    pub fn for_scope(&self, scope: Option<&str>) -> Option<&MemoryPointer> {
        match scope.filter(|scope| !scope.is_empty()) {
            None => self.own(),
            Some(scope) => self.pointers.iter().find(|pointer| pointer.scope == scope),
        }
    }
    pub fn require(&self, class: &str, scope: Option<&str>) -> Result<&MemoryPointer> {
        self.for_scope(scope)
            .filter(|pointer| pointer.classes.iter().any(|name| name == class))
            .ok_or_else(outside)
    }
}
pub fn classes_of(grant: &ResourceGrant) -> Result<Vec<String>> {
    let raw = grant
        .call_params
        .get("space")
        .and_then(|value| value.as_str())
        .unwrap_or("");
    if raw.trim().is_empty() {
        return Ok(CLASSES.iter().map(|s| (*s).into()).collect());
    }
    let mut classes = Vec::new();
    for class in raw.replace(' ', "").split(',') {
        if !CLASSES.contains(&class) {
            return Err(KernelError::value(format!(
                "Unknown memory class: {}",
                if class.is_empty() { raw } else { class }
            )));
        }
        if !classes.iter().any(|item| item == class) {
            classes.push(class.into());
        }
    }
    Ok(classes)
}
pub fn authorize_resource(grants: &[ResourceGrant], id: &str) -> Result<MemoryPointer> {
    PointerSpace::from_grants("", grants)?
        .pointers
        .into_iter()
        .find(|pointer| !pointer.resource_id.is_empty() && pointer.resource_id == id)
        .ok_or_else(outside)
}
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ContextRef {
    pub resource_id: String,
    pub real_record_id: String,
    pub version: u64,
    pub address: String,
    pub pid: i64,
    pub instance_id: String,
    pub task_id: String,
    pub request_id: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub content: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Selector {
    pub scope: Option<String>,
    pub class_name: String,
    pub start: Option<usize>,
    pub end: Option<usize>,
}
pub fn authorize_selector(grants: &[ResourceGrant], selector: &str) -> Result<Vec<Selector>> {
    let space = PointerSpace::from_grants("", grants)?;
    let allowed = space
        .own()
        .map(|pointer| pointer.classes.as_slice())
        .unwrap_or(&[]);
    let parsed = parse_selector(selector, allowed)?;
    for target in &parsed {
        space.require(&target.class_name, target.scope.as_deref())?;
    }
    Ok(parsed)
}
pub fn parse_selector(selector: &str, allowed: &[String]) -> Result<Vec<Selector>> {
    if selector.trim().is_empty() {
        return Ok(CLASSES
            .iter()
            .filter(|class| allowed.iter().any(|s| s == **class))
            .map(|class| Selector {
                scope: None,
                class_name: (*class).into(),
                start: None,
                end: None,
            })
            .collect());
    }
    let mut parsed = Vec::new();
    for part in selector.replace(',', " ").split_whitespace() {
        let pieces: Vec<_> = part.split('/').filter(|part| !part.is_empty()).collect();
        if pieces.is_empty() {
            return Err(KernelError::value("Bad address"));
        }
        let (scope, class, rest) = if CLASSES.contains(&pieces[0]) {
            (None, pieces[0], &pieces[1..])
        } else if pieces.len() == 1 {
            parsed.extend(
                CLASSES
                    .iter()
                    .filter(|class| allowed.iter().any(|s| s == **class))
                    .map(|class| Selector {
                        scope: Some(pieces[0].into()),
                        class_name: (*class).into(),
                        start: None,
                        end: None,
                    }),
            );
            continue;
        } else {
            (Some(pieces[0].into()), pieces[1], &pieces[2..])
        };
        if !CLASSES.contains(&class) {
            return Err(KernelError::value(format!("Unknown memory class: {class}")));
        }
        if !allowed.iter().any(|item| item == class) {
            return Err(outside());
        }
        let (start, end) = match rest {
            [] => (None, None),
            [span] => {
                let (left, right) = span.split_once('-').unwrap_or((span, span));
                let start = left
                    .trim()
                    .parse::<usize>()
                    .map_err(|_| KernelError::value("Bad address"))?;
                let end = right
                    .trim()
                    .parse::<usize>()
                    .map_err(|_| KernelError::value("Bad address"))?;
                if end < start {
                    return Err(KernelError::value("Bad address"));
                }
                (Some(start), Some(end))
            }
            _ => return Err(KernelError::value("Bad address")),
        };
        parsed.push(Selector {
            scope,
            class_name: class.into(),
            start,
            end,
        });
    }
    Ok(parsed)
}
