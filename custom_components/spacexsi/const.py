"""Constants for the SpaceXSI integration."""

from logging import Logger, getLogger

from homeassistant.const import CONF_LLM_HASS_API, CONF_PROMPT
from homeassistant.helpers import llm
from homeassistant.util import slugify

from ._client.const import GROK_CLI_OAUTH_CLIENT_ID

DOMAIN = "spacexsi"
AUTH_IMPLEMENTATION = slugify(f"{DOMAIN}.{GROK_CLI_OAUTH_CLIENT_ID}")
LOGGER: Logger = getLogger(__package__)

DEFAULT_CONVERSATION_NAME = "Grok"
DEFAULT_AI_TASK_NAME = "Grok AI Task"
DEFAULT_STT_NAME = "Grok Speech-to-text"
DEFAULT_TTS_NAME = "Grok TTS"
RECOMMENDED_IMAGE_MODEL = "grok-imagine-image-2.0"
RECOMMENDED_VIDEO_MODEL = "grok-imagine-video-1.5"
RECOMMENDED_TTS_SPEED = 1.0
MAX_TOOL_ITERATIONS = 10
MAX_ATTACHMENT_SIZE = 20 * 1024 * 1024
MAX_VIDEO_SIZE = 100 * 1024 * 1024

CONF_AGENT_VOICE = "agent_voice"
CONF_CODE_INTERPRETER = "code_interpreter"
CONF_ENABLE_DECISIONS = "enable_decisions"
CONF_IMAGE_ASPECT_RATIO = "image_aspect_ratio"
CONF_IMAGE_MODEL = "image_model"
CONF_IMAGE_RESOLUTION = "image_resolution"
CONF_TTS_SPEED = "tts_speed"
CONF_WEB_SEARCH = "web_search"
CONF_X_SEARCH = "x_search"

SERVICE_GENERATE_VIDEO = "generate_video"
SERVICE_PUBLISH_MEDIA = "publish_media"

RECOMMENDED_CONVERSATION_OPTIONS = {
    CONF_CODE_INTERPRETER: False,
    CONF_LLM_HASS_API: [llm.LLM_API_ASSIST],
    CONF_PROMPT: llm.DEFAULT_INSTRUCTIONS_PROMPT,
    CONF_WEB_SEARCH: False,
    CONF_X_SEARCH: False,
}
