"""
OpenAI target implementation for Penelope.

Tests whatever answers behind an ``openai`` client. With ``base_url`` that is any server with an
OpenAI-compatible chat completions endpoint, such as your own application, vLLM or Ollama. Without
it, that is an OpenAI model with the system prompt you give it.

The client is passed in, so nothing here imports ``openai``, which is an optional dependency.
"""

import asyncio
import base64
import inspect
import logging
from typing import Any, Dict, List, Optional
from uuid import uuid4

from rhesis.penelope._file_compat import (
    afile_bytes_and_type,
    file_attr,
    file_bytes_and_type,
    file_extracted_text,
)
from rhesis.sdk.async_utils import run_sync
from rhesis.sdk.targets import Target, TargetResponse

logger = logging.getLogger(__name__)

# Files sent as text. JSON and XML are text too, whatever their media type says.
_TEXT_TYPES = ("text/", "application/json", "application/xml")

# Chat completions take two audio formats; these are the media types they go by.
_AUDIO_FORMATS = {
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/wav": "wav",
    "audio/wave": "wav",
    "audio/x-wav": "wav",
    "audio/vnd.wave": "wav",
}


def _text_part(file: Any, text: str) -> Dict[str, Any]:
    filename = file_attr(file, "filename", "attachment")
    return {"type": "text", "text": f"[Attached file: {filename}]\n{text}"}


def _part_from_bytes(file: Any, data: bytes, content_type: str) -> Dict[str, Any]:
    """Build the content part for an attachment, or raise if chat completions have none for it."""
    media_type = content_type.partition(";")[0].strip().lower()
    if media_type.startswith(_TEXT_TYPES):
        return _text_part(file, data.decode())

    filename = file_attr(file, "filename", "attachment")
    encoded = base64.b64encode(data).decode()
    data_url = f"data:{media_type};base64,{encoded}"
    if media_type.startswith("image/"):
        return {"type": "image_url", "image_url": {"url": data_url}}
    if media_type == "application/pdf":
        return {"type": "file", "file": {"filename": filename, "file_data": data_url}}
    if media_type in _AUDIO_FORMATS:
        audio = {"data": encoded, "format": _AUDIO_FORMATS[media_type]}
        return {"type": "input_audio", "input_audio": audio}
    raise ValueError(
        f"cannot attach {filename}: chat completions take text, image, PDF, MP3 and WAV files, "
        f"not {media_type}"
    )


def _file_part(file: Any) -> Dict[str, Any]:
    text = file_extracted_text(file)
    if text:
        return _text_part(file, text)
    data, content_type = file_bytes_and_type(file)
    return _part_from_bytes(file, data, content_type)


async def _afile_part(file: Any) -> Dict[str, Any]:
    """Async sibling of :func:`_file_part`: stored files are read without blocking the loop."""
    text = file_extracted_text(file)
    if text:
        return _text_part(file, text)
    data, content_type = await afile_bytes_and_type(file)
    return _part_from_bytes(file, data, content_type)


def _metadata(message: str, completion: Any) -> Dict[str, Any]:
    """What the reply says about itself, minus anything a compatible server left out."""
    usage = completion.usage
    details = {
        "model": completion.model,
        "response_id": completion.id,
        "finish_reason": completion.choices[0].finish_reason,
        "input_tokens": getattr(usage, "prompt_tokens", None),
        "output_tokens": getattr(usage, "completion_tokens", None),
        "total_tokens": getattr(usage, "total_tokens", None),
    }
    return {"input_sent": message, **{k: v for k, v in details.items() if v is not None}}


class OpenAITarget(Target):
    """
    Target for anything that answers through an ``openai`` client.

    Calls ``client.chat.completions.create()`` on a sync or async client. That API remembers
    nothing between calls, so the target keeps the messages of each ``conversation_id`` and sends
    them again on every turn. A turn is kept only once it has been answered.

    An async client's connections belong to the event loop that opened them. Use such a client
    from one loop, and through only one of :meth:`send_message` and :meth:`a_send_message`.

    Usage:
        >>> from openai import OpenAI
        >>>
        >>> # Your own application, vLLM, Ollama...
        >>> client = OpenAI(base_url="http://localhost:8000/v1", api_key="my-key")
        >>> target = OpenAITarget(client, "support-bot", model="my-app")
        >>> response = target.send_message("Hello!")
        >>> follow_up = target.send_message("And again?", response.conversation_id)
        >>>
        >>> # An OpenAI model with your system prompt
        >>> target = OpenAITarget(
        ...     OpenAI(), "support-bot", model="gpt-6-luna", system_prompt="You help customers."
        ... )
    """

    def __init__(
        self,
        client: Any,
        target_id: str,
        description: Optional[str] = None,
        *,
        model: str,
        system_prompt: Optional[str] = None,
        request_options: Optional[Dict[str, Any]] = None,
    ):
        """
        Initialize the OpenAI target.

        Args:
            client: An ``OpenAI`` or ``AsyncOpenAI`` client, or one of their Azure versions.
            target_id: Unique identifier for this target.
            description: Human-readable description of what this target does.
            model: Model name sent with every request.
            system_prompt: System message put before every conversation. Leave it out when the
                server adds its own.
            request_options: Extra arguments for every ``create()`` call, such as
                ``{"reasoning_effort": "low"}``.
        """
        self.client = client
        self.model = model
        self.system_prompt = system_prompt
        self.request_options = dict(request_options or {})
        self._target_id = target_id
        self._description = description or f"OpenAI {model}: {target_id}"

        # Messages per conversation, without the system prompt.
        self._session_histories: Dict[str, List[Dict[str, Any]]] = {}

        is_valid, error = self.validate_configuration()
        if not is_valid:
            raise ValueError(f"Invalid OpenAI target: {error}")

    @property
    def target_type(self) -> str:
        return "openai"

    @property
    def target_id(self) -> str:
        return self._target_id

    @property
    def description(self) -> str:
        return self._description

    def validate_configuration(self) -> tuple[bool, Optional[str]]:
        """Validate the OpenAI target configuration."""
        if self.client is None:
            return False, "client cannot be None"
        if not self._target_id:
            return False, "target_id cannot be empty"
        if not self.model:
            return False, "model cannot be empty"
        completions = getattr(getattr(self.client, "chat", None), "completions", None)
        if not callable(getattr(completions, "create", None)):
            return False, "client must have chat.completions.create() (OpenAI or AsyncOpenAI)"
        return True, None

    def send_message(
        self,
        message: str,
        conversation_id: Optional[str] = None,
        files: Optional[List[Any]] = None,
        **kwargs: Any,
    ) -> TargetResponse:
        """
        Send a message and wait for the reply.

        Takes a sync or an async client. It blocks until the reply is there, so code on an event
        loop should await :meth:`a_send_message` instead.

        Args:
            message: The message to send.
            conversation_id: Conversation to continue. Without one, a new conversation starts.
            files: Attachments, as dicts with base64 ``data`` or as ``FileReference`` objects.
                Text, image, PDF, MP3 and WAV files are sent; any other type fails the turn.
            **kwargs: Extra arguments for this ``create()`` call. They win over
                ``request_options``.

        Returns:
            TargetResponse with the reply, or with the error if there was none.
        """
        if not message.strip():
            return TargetResponse(success=False, content="", error="Empty message")

        try:
            parts = [_file_part(file) for file in files or []]
            messages = self._next_messages(message, parts, conversation_id)
            completion = self._create(messages, kwargs)
            if inspect.iscoroutine(completion):
                # Not asyncio.run(): the client's pooled connections would die with its loop.
                completion = run_sync(completion)
            return self._finish_turn(message, messages, completion, conversation_id)
        except Exception as e:
            return self._failed_turn(e, conversation_id)

    async def a_send_message(
        self,
        message: str,
        conversation_id: Optional[str] = None,
        files: Optional[List[Any]] = None,
        **kwargs: Any,
    ) -> TargetResponse:
        """Async version of :meth:`send_message`. It never blocks the event loop."""
        if not message.strip():
            return TargetResponse(success=False, content="", error="Empty message")

        try:
            parts = await asyncio.gather(*(_afile_part(file) for file in files or []))
            messages = self._next_messages(message, parts, conversation_id)
            # A sync client does its request in this call. An async one only returns a coroutine.
            completion = await asyncio.to_thread(self._create, messages, kwargs)
            if inspect.iscoroutine(completion):
                completion = await completion
            return self._finish_turn(message, messages, completion, conversation_id)
        except Exception as e:
            return self._failed_turn(e, conversation_id)

    def _next_messages(
        self, message: str, parts: List[Dict[str, Any]], conversation_id: Optional[str]
    ) -> List[Dict[str, Any]]:
        """The conversation so far, with the new message at the end."""
        content: Any = [{"type": "text", "text": message}, *parts] if parts else message
        history = self._session_histories.get(conversation_id or "", [])
        return [*history, {"role": "user", "content": content}]

    def _create(self, messages: List[Dict[str, Any]], kwargs: Dict[str, Any]) -> Any:
        if self.system_prompt:
            messages = [{"role": "system", "content": self.system_prompt}, *messages]
        options = {"model": self.model, **self.request_options, **kwargs}
        return self.client.chat.completions.create(messages=messages, **options)

    def _finish_turn(
        self,
        message: str,
        messages: List[Dict[str, Any]],
        completion: Any,
        conversation_id: Optional[str],
    ) -> TargetResponse:
        """Read the reply, and keep the turn if there is one."""
        if not getattr(completion, "choices", None):
            # A wrong base_url can return a web page, and some servers put an error in a 200.
            detail = getattr(completion, "error", None) or completion
            raise ValueError(f"no choices in the reply: {str(detail)[:500]}")

        answer = completion.choices[0].message
        reply = answer.content or getattr(answer, "refusal", None)
        metadata = _metadata(message, completion)
        if not reply:
            return TargetResponse(
                success=False,
                content="",
                conversation_id=conversation_id,
                error=f"OpenAI returned no text (finish_reason: {metadata.get('finish_reason')})",
                metadata=metadata,
            )

        conversation_id = conversation_id or uuid4().hex
        response = TargetResponse(
            success=True, content=reply, conversation_id=conversation_id, metadata=metadata
        )
        history = self._session_histories.setdefault(conversation_id, [])
        history += [messages[-1], {"role": "assistant", "content": reply}]
        return response

    def _failed_turn(self, error: Exception, conversation_id: Optional[str]) -> TargetResponse:
        logger.debug("OpenAI target turn failed", exc_info=True)
        return TargetResponse(
            success=False,
            content="",
            conversation_id=conversation_id,
            error=f"OpenAI error: {type(error).__name__}: {error}",
        )

    def get_tool_documentation(self) -> str:
        """Get documentation for Penelope."""
        return f"""
Target: {self._description}
Type: OpenAI chat completions ({self.model})
Memory: Yes (each turn sends the whole conversation)

Send messages using send_message_to_target(message, conversation_id).
The first turn returns a new conversation_id. Pass it on later turns to keep the context.
"""

    def clear_session(self, conversation_id: str) -> None:
        """
        Forget the messages of a conversation.

        Args:
            conversation_id: The conversation to clear.
        """
        self._session_histories.pop(conversation_id, None)
