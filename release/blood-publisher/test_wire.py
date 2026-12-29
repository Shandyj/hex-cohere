"""Check the Swift fixture's signed bytes against the actual publisher."""
import sys

from channel import manifest, read_pointer, require


def main():
    key, sep, wire = sys.stdin.buffer.read(2114).partition(b"\n")
    require(sep and len(key) == 64, "Missing public test key")
    signed = read_pointer(wire, key.decode("ascii"))
    candidate = dict(source=signed["source"], tree=signed["tree"], build=signed["build"],
                     version=signed["version"], zip=dict(size=signed["size"], sha256=signed["sha256"]),
                     dmg=dict(sha256=signed["dmg_sha256"]))
    require(wire.partition(b"\n")[2] == manifest(candidate), "Publisher and Swift disagree on wire bytes")
    print("ok: Swift and publisher agree on signed Blood manifest")


if __name__ == "__main__":
    main()
