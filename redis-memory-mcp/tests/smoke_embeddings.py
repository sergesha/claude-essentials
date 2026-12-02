"""Exercise the isolated service through its HTTP API, inside its container."""

from importlib.util import find_spec
import json
import math
import os
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

from embedding import endpoint_info


def read(url):
    with urlopen(url, timeout=30) as response:
        return json.load(response)


def main():
    assert find_spec('mcp') is None and find_spec('redis') is None
    base = f"http://127.0.0.1:{os.getenv('EMBED_PORT', '80')}"
    deadline = time.monotonic() + 180
    while True:
        try:
            assert read(f'{base}/health') == {'status': 'ok'}
            break
        except URLError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(2)

    assert read(f'{base}/info') == endpoint_info()
    payload = json.dumps({'inputs': ['A small Docker image', 'A different sentence']}).encode()
    vectors = read(Request(f'{base}/embed', payload, {'Content-Type': 'application/json'}))
    assert len(vectors) == 2 and vectors[0] != vectors[1]
    for vector in vectors:
        assert len(vector) == 768 and math.isclose(math.hypot(*vector), 1.0, abs_tol=1e-5)
    print('EmbeddingGemma Q4 served two normalized vectors without MCP or Redis dependencies.')


if __name__ == '__main__':
    main()
