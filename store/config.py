"""Environment-based configuration.

Secrets are read from the environment (or an untracked instance/store.env loaded by
the process manager). Nothing secret is committed to the repository.
"""
import json
import os
from pathlib import Path


def _bool(v, default=False):
    if v is None:
        return default
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def _prices(raw):
    """Extra AI prices from the environment. A typo there is ignored: it must never stop the store from starting."""
    try:
        return {str(k): (float(v[0]), float(v[1])) for k, v in json.loads(raw or "{}").items()}
    except (ValueError, TypeError, AttributeError, IndexError, KeyError):
        return {}


class Config:
    ENV = "development"
    TESTING = False
    DEBUG = False

    # Paths: never inside BossOS's /mnt/dogestoredata/dstore tree.
    DATA_DIR = Path(os.environ.get("STORE_DATA_DIR", Path(__file__).resolve().parent.parent / "instance"))
    DATABASE = None  # set in finalize()
    UPLOAD_DIR = None

    SECRET_KEY = os.environ.get("STORE_SECRET_KEY")
    SESSION_COOKIE_NAME = "ds_session"
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = True
    PERMANENT_SESSION_LIFETIME = 60 * 60 * 24 * 14
    MAX_CONTENT_LENGTH = 12 * 1024 * 1024  # uploads

    PUBLIC_BASE_URL = os.environ.get("STORE_PUBLIC_URL", "https://dogecoin.store")
    EXTRA_HOSTS = os.environ.get("STORE_EXTRA_HOSTS", "")   # other names production answers under, comma-separated (www and the wallet's are known)

    # Blockchain adapters: "blockcypher", "rpc", or "blockcypher,rpc" (cross-check)
    CHAIN_ADAPTERS = os.environ.get("STORE_CHAIN_ADAPTERS", "blockcypher")
    DOGE_RPC_URL = os.environ.get("DOGE_RPC_URL")          # e.g. http://127.0.0.1:22555
    DOGE_RPC_USER = os.environ.get("DOGE_RPC_USER")
    DOGE_RPC_PASSWORD = os.environ.get("DOGE_RPC_PASSWORD")
    BLOCKCYPHER_TOKEN = os.environ.get("BLOCKCYPHER_TOKEN")  # optional, raises rate limits
    CHAIN_TIMEOUT = float(os.environ.get("STORE_CHAIN_TIMEOUT", "8"))

    # Optional BossOS integration (off unless configured). Never required for store operation.
    BOSSOS_URL = os.environ.get("BOSSOS_URL", "https://bossbuilders.ca")
    # Dogecoin.Store Wallet: its own host keeps the keys away from the rest of the site's pages.
    WALLET_HOST = os.environ.get("STORE_WALLET_HOST", "")                 # e.g. wallet.dogecoin.store ("" = same host)
    SOCIAL_HOST = os.environ.get("STORE_SOCIAL_HOST", "")                 # e.g. social.dogecoin.store; needed in production
    SOCIAL_RELAYS = os.environ.get("STORE_SOCIAL_RELAYS", "")             # wss://a/dsocial,wss://b/dsocial: three or more, two or more operators
    WALLET_ORIGINS = os.environ.get("STORE_WALLET_ORIGINS", "")           # store origins the wallet may answer, comma-separated
    DOGINALS_INDEXER_URL = os.environ.get("DOGINALS_INDEXER_URL", "")      # ord-style indexer(s), comma-separated, tried in order
    DOGINALS_INDEXER_TOKEN = os.environ.get("DOGINALS_INDEXER_TOKEN", "")  # sent as X-Indexer-Key (our own indexers check it)
    BOSSOS_HEALTH_PATH = "/healthz"

    # DogeWorld live server (dogeworld/realtime). The secret is shared by the store and the realtime
    # service only; it signs 2-minute admission tickets. Unset = the world loads, live play is off.
    DOGEWORLD_TICKET_SECRET = os.environ.get("DOGEWORLD_TICKET_SECRET")
    DOGEWORLD_REALTIME_URL = os.environ.get("DOGEWORLD_REALTIME_URL", "/dogeworld/ws")

    # Ðnode: the hub (deploy/network/hub.mjs) relays requests to people's nodes, which connect outward,
    # so nobody opens a port. The secret is shared by the store and the hub only; it signs node tokens.
    NETWORK_HUB_SECRET = os.environ.get("NETWORK_HUB_SECRET")
    NETWORK_HUB_URL = os.environ.get("NETWORK_HUB_URL", "http://127.0.0.1:5082")
    # More hubs on other servers, so nodes stay connected if one stops: "https://host/network/hub|secret,..." (own secret each).
    NETWORK_EXTRA_HUBS = os.environ.get("NETWORK_EXTRA_HUBS", "")
    # Ed25519 seed (64 hex) that signs the public list of hubs and nodes. Blank = the list is served unsigned.
    NETWORK_DIRECTORY_KEY = os.environ.get("NETWORK_DIRECTORY_KEY", "")
    # Ðnode ids (comma separated) allowed to hold private ÐMedia rooms. Keep this to the owner's own node until the
    # end-to-end encryption has been proven in real use.
    NETWORK_MEDIA_PRIVATE_NODES = os.environ.get("NETWORK_MEDIA_PRIVATE_NODES", "")
    # ÐMedia apps (public keys only, "id:hexkey,..."): their passes are honoured, and they may fetch the members list
    # with coordinator addresses. Example: lived:<LiveÐ's 64-hex Ed25519 public key>
    NETWORK_MEDIA_APPS = os.environ.get("NETWORK_MEDIA_APPS", "")
    # The ÐMedia server bundle (deploy/dnode/bundle.sh in the dmedia repo) that trusted Ðnodes install with
    # `dnode.py media --setup`. Empty: nobody can set ÐMedia up from the store.
    DMEDIA_BUNDLE_FILE = os.environ.get("DMEDIA_BUNDLE_FILE", "")
    NETWORK_PUBLIC_HUB_URL = os.environ.get("NETWORK_PUBLIC_HUB_URL")      # default: <site>/network/hub (nginx -> hub)

    # DogeAI (AI executive). The key lives only in store.env on the server. No key = DogeAI says it isn't connected.
    DOGEAI_API_KEY = os.environ.get("DOGEAI_API_KEY") or os.environ.get("ANTHROPIC_API_KEY")
    DOGEAI_MODEL = os.environ.get("DOGEAI_MODEL", "claude-sonnet-5-5")          # CEO conversations
    DOGEAI_FAST_MODEL = os.environ.get("DOGEAI_FAST_MODEL", "claude-haiku-5-5")  # DogeWorld guide for players
    DOGEAI_API_URL = os.environ.get("DOGEAI_API_URL", "https://api.anthropic.com/v1/messages")
    DOGEAI_PROVIDER = os.environ.get("DOGEAI_PROVIDER", "")                     # anthropic | openai | gemini | blank = whichever key is set (never Gemini)
    DOGEAI_OPENAI_API_KEY = os.environ.get("DOGEAI_OPENAI_API_KEY") or os.environ.get("OPENAI_API_KEY")
    DOGEAI_OPENAI_MODEL = os.environ.get("DOGEAI_OPENAI_MODEL", "gpt-6.2-sol")       # CEO conversations
    DOGEAI_OPENAI_FAST_MODEL = os.environ.get("DOGEAI_OPENAI_FAST_MODEL", "gpt-6-luna")  # DogeWorld guide
    DOGEAI_OPENAI_API_URL = os.environ.get("DOGEAI_OPENAI_API_URL", "https://api.openai.com/v1/responses")
    DOGEAI_GEMINI_API_KEY = os.environ.get("DOGEAI_GEMINI_API_KEY")                  # used only if Gemini is chosen or allowed as a fallback
    DOGEAI_GEMINI_MODEL = os.environ.get("DOGEAI_GEMINI_MODEL", "gemini-4-hydrogen")            # CEO conversations
    DOGEAI_GEMINI_FAST_MODEL = os.environ.get("DOGEAI_GEMINI_FAST_MODEL", "gemini-3.5-flash-lite")  # DogeWorld guide
    DOGEAI_GEMINI_API_URL = os.environ.get("DOGEAI_GEMINI_API_URL", "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent")
    # US dollars per million tokens (input, output), list prices checked 2026-12-27. Only for the cost estimate in Admin.
    # Add or correct prices without a release: DOGEAI_PRICES='{"model-name":[2,10]}'
    DOGEAI_PRICES = {"claude-sonnet-5-5": (2, 10), "claude-haiku-5-5": (0.10, 0.50), "gpt-6.2-sol": (2, 10), "gpt-6-luna": (0.10, 0.50),
                     "gemini-4-hydrogen": (1.50, 7.50), "gemini-3.5-flash-lite": (0.30, 2.50), **_prices(os.environ.get("DOGEAI_PRICES"))}
    # DogeAI Artist (Studio): OpenAI image generation + the free moderation check. Same OpenAI key as DogeAI.
    DOGEAI_IMAGE_MODEL = os.environ.get("DOGEAI_IMAGE_MODEL", "gpt-image-2")
    DOGEAI_IMAGE_QUALITY = os.environ.get("DOGEAI_IMAGE_QUALITY", "medium")
    OPENAI_BASE = os.environ.get("OPENAI_BASE", "https://api.openai.com/v1")

    RATE_LIMITS = {
        "login": (10, 300),          # 10 per 5 min per IP
        "network_pair": (20, 3600),
        "indexer_relay": (600, 600),
        "drop_save": (60, 3600),
        "wallet_inscribe": (600, 600),
        "network_claim": (240, 3600),
        "dnode_api": (1200, 600),
        "dnode_media_setup": (30, 3600),   # ÐMedia bundle downloads and port checks, per address
        "dnode_asset": (30, 3600),
        "dnode_txchain": (300, 600),
        "dnode_service": (600, 600),
        "dnode_service_bad": (30, 600),
        "dnode_asset_content": (60, 600),
        "register": (5, 3600),
        "checkout": (20, 600),
        "payment_check": (60, 300),
        "wallet_challenge": (20, 600),
        "social_signin": (20, 600),
        "shopbuilder": (30, 600),
        "upload": (30, 3600),
        "dogeworld_ticket": (60, 600),
        "dogeai_exec": (60, 3600),
        "artist_job": (40, 3600),
        "dogeai_guide": (20, 3600),
        "dogeworld_profile": (60, 600),
        "wallet_coins": (120, 600),
        "wallet_send": (20, 600),
        "wallet_treasury": (120, 600),
        "shared_relay": (2000, 600),     # OG Wallet's relay: every BossOS user arrives from BossOS's one server address
        "world_relay": (3000, 600),      # ÐWallet asking the nodes about DogeWorld (a status every few seconds while it's open)
    }

    @classmethod
    def finalize(cls, app):
        data = Path(app.config["DATA_DIR"])
        data.mkdir(parents=True, exist_ok=True)
        app.config.setdefault("DATABASE", None)
        if not app.config["DATABASE"]:
            app.config["DATABASE"] = str(data / "store.sqlite")
        if not app.config.get("UPLOAD_DIR"):
            app.config["UPLOAD_DIR"] = str(data / "uploads")
        Path(app.config["UPLOAD_DIR"]).mkdir(parents=True, exist_ok=True)


class DevelopmentConfig(Config):
    ENV = "development"
    DOGEWORLD_TICKET_SECRET = os.environ.get("DOGEWORLD_TICKET_SECRET") or "dev-only-dogeworld-secret"
    DEBUG = True
    SESSION_COOKIE_SECURE = False
    SECRET_KEY = os.environ.get("STORE_SECRET_KEY") or "dev-only-not-secret"
    PUBLIC_BASE_URL = os.environ.get("STORE_PUBLIC_URL", "http://127.0.0.1:5080")


class TestingConfig(DevelopmentConfig):
    ENV = "testing"
    DOGEWORLD_TICKET_SECRET = "test-dogeworld-ticket-secret"
    NETWORK_HUB_SECRET = "test-network-hub-secret"
    DOGEWORLD_SKIP_ENGINE_CHECK = True
    DOGEAI_API_KEY = None
    DOGEAI_OPENAI_API_KEY = None
    DOGEAI_GEMINI_API_KEY = None
    DOGEAI_PROVIDER = ""
    TESTING = True
    DEBUG = False
    CHAIN_ADAPTERS = "fake"


class StagingConfig(Config):
    ENV = "staging"


class ProductionConfig(Config):
    ENV = "production"


CONFIGS = {
    "development": DevelopmentConfig,
    "testing": TestingConfig,
    "staging": StagingConfig,
    "production": ProductionConfig,
}


def get_config(name=None):
    name = (name or os.environ.get("STORE_ENV") or "development").lower()
    if name not in CONFIGS:
        raise RuntimeError(f"Unknown STORE_ENV {name!r}")
    return CONFIGS[name]
