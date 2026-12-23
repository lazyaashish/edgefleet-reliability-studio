"""Stage only explicitly reviewed, regular files. Never publishes anything."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import sys

ROOT=Path(__file__).resolve().parents[1]
LIST="release-files.txt"
MAX_FILE_BYTES=4*1024*1024
MAX_TOTAL_BYTES=8*1024*1024

def reviewed_names(root):
    path=root/LIST
    if path.is_symlink() or not path.is_file():
        raise ValueError("missing regular allowlist")
    names=[line for line in path.read_text(encoding="utf-8").splitlines() if line and not line.startswith("#")]
    if names!=sorted(set(names)) or LIST not in names:
        raise ValueError("allowlist must be sorted/distinct and include itself")
    for name in names:
        p=PurePosixPath(name)
        if (not re.fullmatch(r"[a-zA-Z0-9._/-]+",name) or p.is_absolute() or p.as_posix()!=name
            or any(part in (".","..",".git",".venv","__pycache__") for part in p.parts)
            or name.endswith((".db",".sqlite",".pyc",".pem",".key",".pdf",".zip"))
            or "BUILD_CHECKPOINT" in name or ".env" in p.parts):
            raise ValueError(f"unsafe release path: {name}")
    return names

def file_bytes(root,name):
    parts=PurePosixPath(name).parts
    path=root
    for part in parts:
        path=path/part
        if path.is_symlink():raise ValueError(f"symlink not allowed: {name}")
    if not path.is_file() or path.stat().st_size>MAX_FILE_BYTES:
        raise ValueError(f"missing, nonregular or oversized release file: {name}")
    data=path.read_bytes()
    if len(data)>MAX_FILE_BYTES or b"\0" in data:raise ValueError(f"non-text or oversized file: {name}")
    data.decode("utf-8",errors="strict")
    return data

def manifest(root,strict=False):
    root=Path(root)
    names=reviewed_names(root)
    if strict:
        actual=set()
        for parent,dirs,files in os.walk(root,followlinks=False):
            if Path(parent)==root:
                # Git checkout metadata is not part of the release payload.
                dirs[:]=[d for d in dirs if d!=".git"]
            for directory in dirs:
                if (Path(parent)/directory).is_symlink():raise ValueError("unexpected directory link in release")
            for f in files:actual.add((Path(parent)/f).relative_to(root).as_posix())
        if actual!=set(names):raise ValueError(f"release inventory mismatch: extra={sorted(actual-set(names))}; missing={sorted(set(names)-actual)}")
    files=[]
    for name in names:
        b=file_bytes(root,name)
        files.append({"path":name,"bytes":len(b),"sha256":hashlib.sha256(b).hexdigest()})
    total=sum(row["bytes"] for row in files)
    if total>MAX_TOTAL_BYTES:raise ValueError("release payload exceeds byte budget")
    digest=hashlib.sha256(json.dumps(files,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    return {"schema":"edgefleet-release-manifest-v1","files":files,"total_bytes":total,"payload_sha256":digest}

def stage(source,destination):
    source,destination=Path(source),Path(destination)
    if destination.exists() or destination.is_symlink():raise ValueError("stage destination must not exist")
    if destination.resolve().is_relative_to(source.resolve()):raise ValueError("stage outside source repository")
    before=manifest(source)
    destination.mkdir(parents=False,exist_ok=False)
    for entry in before["files"]:
        name=entry["path"]
        target=destination/name
        target.parent.mkdir(parents=True,exist_ok=True)
        # Save exactly the reviewed bytes; no access to other files.
        target.write_bytes(file_bytes(source,name))
    after=manifest(destination,strict=True)
    if before!=after:raise ValueError("source changed during staging; do not publish this copy")
    return after

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--strict",action="store_true",help="Reject any unexpected files in a clean release checkout.")
    ap.add_argument("--stage",type=Path,help="Copy reviewed files into new directory outside this source.")
    args=ap.parse_args()
    try:
        result=stage(ROOT,args.stage) if args.stage else manifest(ROOT,args.strict)
    except (ValueError,OSError,UnicodeError) as e:
        print(f"Release check failed: {e}",file=sys.stderr)
        return 1
    print(json.dumps(result,indent=2,sort_keys=True))
    return 0

if __name__=="__main__":raise SystemExit(main())
