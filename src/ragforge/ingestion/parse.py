"""Run native parsers in a short-lived, resource-limited worker subprocess."""

import json
import resource
import sys

import ragcore


def main() -> int:
    resource.setrlimit(resource.RLIMIT_CPU, (60, 60))
    resource.setrlimit(resource.RLIMIT_AS, (2 * 1024**3, 2 * 1024**3))
    resource.setrlimit(resource.RLIMIT_FSIZE, (128 * 1024**2, 128 * 1024**2))
    path, extension, tokens, overlap = sys.argv[1:]
    try:
        pages, chunks = ragcore.process_file(path, extension, int(tokens), int(overlap))
    except ValueError as exc:
        print(str(exc)[:500], file=sys.stderr)
        return 2
    print(pages)
    for chunk in chunks:
        print(json.dumps(chunk, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
