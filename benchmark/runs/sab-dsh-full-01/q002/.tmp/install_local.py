import urllib.request, json, os, re, sys, zipfile
root=os.getcwd()
wdir=os.path.join(root,'.wheels'); pdir=os.path.join(root,'.pydeps')
os.makedirs(wdir,exist_ok=True); os.makedirs(pdir,exist_ok=True)
queue=sys.argv[1:] or ['numpy','pandas','openpyxl','scikit-learn','shap']
seen=set()

def compatible(fn):
    if not fn.endswith('.whl'): return False
    low=fn.lower()
    if 'win_amd64' not in low and 'none-any' not in low: return False
    # exclude 32-bit or other platforms
    if ('win32' in low or 'win_arm64' in low or 'manylinux' in low or 'macosx' in low): return False
    tags=[]
    parts=fn[:-4].split('-')
    # tags can contain multiple with dots in last 2 fields
    py=parts[-3]; abi=parts[-2]; plat=parts[-1]
    if plat=='any': return py.startswith('py3') or 'py2.py3' in py
    if plat!='win_amd64': return False
    return ('cp313' in py or 'abi3' in abi or 'none' in abi) and ('cp313' in py or 'abi3' in abi or 'py3' in py)

def pick(name):
    url=f'https://pypi.org/pypi/{name}/json'
    with urllib.request.urlopen(url,timeout=60) as r:
        d=json.load(r)
    ver=d['info']['version']
    files=d['releases'].get(ver,[])
    cands=[f for f in files if compatible(f['filename'])]
    if not cands:
        # try recent versions
        vers=sorted(d['releases'].keys(), key=lambda s:[int(x) if x.isdigit() else 0 for x in re.split(r'[.]',s)], reverse=True)
        for v in vers[:20]:
            cands=[f for f in d['releases'].get(v,[]) if compatible(f['filename'])]
            if cands: ver=v; break
    if not cands:
        raise RuntimeError(f'No compatible wheel for {name}')
    c=cands[0]
    return ver, c['filename'], c['url']

def norm(n): return re.sub(r'[-_.]+','-',n).lower()

while queue:
    raw=queue.pop(0)
    name=re.split(r'[\s\[<>=!~;]',raw.strip())[0]
    if not name or name=='' or name.lower() in ('python','extra'):
        continue
    key=norm(name)
    if key in seen: continue
    seen.add(key)
    try:
        ver,fn,url=pick(name)
    except Exception as e:
        print('SKIP',name,e); continue
    path=os.path.join(wdir,fn)
    if not os.path.exists(path):
        print('Downloading',fn,flush=True)
        urllib.request.urlretrieve(url,path)
    print('Extracting',fn,flush=True)
    with zipfile.ZipFile(path) as z:
        z.extractall(pdir)
        meta=[n for n in z.namelist() if n.endswith('.dist-info/METADATA')]
        if meta:
            txt=z.read(meta[0]).decode('utf-8','replace')
            for line in txt.splitlines():
                if line.startswith('Requires-Dist:'):
                    req=line.split(':',1)[1].strip()
                    if 'extra ==' in req or 'extra==' in req:
                        continue
                    queue.append(req)
    print('Installed',name,ver,flush=True)
print('DONE')
