"""Add the DogeWorld WebSocket location to an nginx site file, once. Safe to re-run.

Inserted before the first `location / {` in every server block that proxies to the store,
so it also works after certbot has rewritten the file for HTTPS."""
import re
import sys

BLOCK = """location = /dogeworld/ws {
        proxy_pass http://127.0.0.1:5081;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_set_header Origin $http_origin;
        proxy_read_timeout 300s;
        proxy_send_timeout 300s;
    }
    """


INTERNAL = """location ^~ /dogeworld/internal/ { return 404; }   # live server -> store only, never from outside
    """


HUB = """location ^~ /network/hub/ {   # Boss Node Network: nodes' long-polls -> hub
        proxy_pass http://127.0.0.1:5082;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_read_timeout 60s;
        proxy_send_timeout 60s;
        proxy_buffering off;
        client_max_body_size 8m;
    }
    location ^~ /network/internal/ { return 404; }   # hub -> store only, never from outside
    """


VERSIONED = """location ~ ^/static/v/[0-9a-f]+/(.+)$ {   # versioned DogeWorld assets: the hash changes on every release
        alias {root}$1;
        expires 365d;
        add_header Cache-Control "public, immutable";
    }
    """


def add(text):
    changed = False
    m = re.search(r"location /static/ \{\s*alias ([^;]+);", text)
    root = (m.group(1).strip() if m else "/opt/dogecoin-store/store/static/").rstrip("/") + "/"
    versioned = VERSIONED.replace("{root}", root)
    for marker, block in (("/dogeworld/ws", BLOCK), ("/dogeworld/internal/", INTERNAL), ("/network/hub/", HUB), ("/static/v/", versioned)):
        if marker in text:
            continue
        text, n = re.subn(r"(?m)^(\s*)location / \{(?=[^}]*proxy_pass http://127\.0\.0\.1:5080)",
                          lambda m, b=block: m.group(1) + b + "location / {", text)
        changed = changed or n > 0
    return text, changed


if __name__ == "__main__":
    path = sys.argv[1]
    with open(path) as f:
        text = f.read()
    new, changed = add(text)
    if changed:
        with open(path, "w") as f:
            f.write(new)
    print(f"{path}: {'DogeWorld location added' if changed else 'no change'}")
