import os

# LiteLLM reads these while it is imported, so they are set before any module of the app
# can import it. Without them it loads a .env file into the environment, and downloads its
# price map and Anthropic's beta header list from GitHub. A variable already set wins.
os.environ.setdefault("LITELLM_MODE", "PRODUCTION")
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
os.environ.setdefault("LITELLM_LOCAL_ANTHROPIC_BETA_HEADERS", "True")
