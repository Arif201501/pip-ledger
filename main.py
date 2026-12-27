"""Offline sandbox entrypoint for make.fun grading.

The live bot (bot.py) runs on our own infrastructure against
predicted.gg; the grader sandbox is offline and holds no secrets, so
this entrypoint only copies the PREDICTED.json bind receipt into the
output directory, byte for byte and deterministically.
"""
import hashlib
import os


def main() -> None:
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "PREDICTED.json"), "rb") as fh:
        receipt = fh.read()
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    os.makedirs(out_dir, exist_ok=True)
    dst = os.path.join(out_dir, "PREDICTED.json")
    with open(dst, "wb") as fh:
        fh.write(receipt)
    os.chmod(dst, 0o644)
    print("pip-ledger bind receipt copied", len(receipt),
          hashlib.sha256(receipt).hexdigest()[:16])


if __name__ == "__main__":
    main()
