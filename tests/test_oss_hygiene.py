"""包含未暂存的新文件，排除 gitignore 隔离的本机数据。"""

import re
import subprocess

from support import ROOT, Workspace

PATTERNS = {
    "drive": r"(?i)(?<![a-z0-9])[a-z]:[\\/]",
    "user_home": r"(?i)/(?:home|Users)/[^/\s]+/",
    "email": r"(?i)\b[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}\b",
    "token": r"(?:sk-|xox[baprs]-|gh[pousr]_|github_pat_|AIza)[a-zA-Z0-9_\-]{12,}",
    "bearer": r"(?i)Bearer\s+[a-z0-9._\-]{18,}",
    "private_key": r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----",
    "open_id": r"\bou_[a-zA-Z0-9]{16,}\b",
    "hook": r"(?i)/open-apis/bot/v2/hook/[a-z0-9\-]{12,}",
    "secret_literal": r"""(?i)["']?(?:api[_-]?key|secret|access_token|auth_token|password)["']?\s*[:=]\s*["'][\w.\-]{12,}["']""",
    "private_names": "(?i)" + "|".join(("swen" + "tao-hq", "paios" + "-everselves", "true" + "-north",
                                         "SO" + "CRATE", "Admin" + "istrator")),
}


BINARY_IMAGE_MAGICS = {
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".webp": (b"RIFF",),
    ".gif": (b"GIF87a", b"GIF89a"),
    ".ico": (b"\x00\x00\x01\x00",),
}


def is_verified_binary_image(path):
    magics = BINARY_IMAGE_MAGICS.get(path.suffix.lower())
    if not magics:
        return False
    with path.open("rb") as f:
        head = f.read(16)
    return any(head.startswith(m) for m in magics)


def scan(paths):
    violations = []
    for path in paths:
        if is_verified_binary_image(path):
            continue
        text = path.read_text(encoding="utf-8-sig")
        for category, pattern in PATTERNS.items():
            for match in re.finditer(pattern, text):
                violations.append((path.name, text.count("\n",0,match.start())+1, category))
    return violations


class HygieneTests(Workspace):
    def test_all_tracked_and_candidate_files(self):
        names = subprocess.check_output(["git","ls-files","--cached","--others","--exclude-standard","-z"],cwd=ROOT)
        paths = [ROOT / name.decode("utf-8") for name in names.split(b"\0") if name]
        self.assertIn(ROOT/"src"/"quotapilot"/"service.py", paths)
        self.assertIn(ROOT/"LICENSE", paths)
        violations = scan(paths)
        self.assertFalse(violations, violations)

    def test_synthetic_secret_path_email_and_open_id_are_blocked(self):
        sample = self.root / "synthetic.txt"
        sample.write_text("\n".join(["sk-"+"X"*25, "Z"+":/example", "sample"+"@"+"example.invalid",
                                     "ou_"+"1"*32, "swen"+"tao-hq"]), "utf-8")
        self.assertEqual({row[2] for row in scan([sample])},{"token","drive","email","open_id","private_names"})
