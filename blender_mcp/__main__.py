"""CLI: python -m blender_mcp env | check <job.json> | run <job.json> | status <job_id>"""
import json
import sys
from pathlib import Path

from . import host, schema, supervisor


def main(argv):
    if not argv or argv[0] not in ("env", "check", "run", "status"):
        print(__doc__)
        return 2
    cmd = argv[0]
    if cmd == "env":
        out = host.environment()
    elif cmd == "status":
        out = supervisor.summary(argv[1], supervisor.inspect(argv[1]))
    else:
        job_path = Path(argv[1]).resolve()
        job = json.loads(job_path.read_text(encoding="utf-8"))
        for dep in job.get("dependencies", {}).values():  # CLI convenience: paths relative to the job file
            if isinstance(dep, dict) and "path" in dep and not Path(dep["path"]).is_absolute():
                dep["path"] = str((job_path.parent / dep["path"]).resolve())
        out = {"problems": schema.check(job)} if cmd == "check" else supervisor.run_job(job)
    print(json.dumps(out, indent=1))
    ok = (cmd == "check" and not out["problems"]) or out.get("status") in ("PASS", "verified")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
