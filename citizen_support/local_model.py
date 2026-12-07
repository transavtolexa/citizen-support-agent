"""Local text generation with MLX LM on Apple Silicon."""

from importlib.util import find_spec
from pathlib import Path
from threading import Lock


class LocalModel:
    def __init__(self, path: Path) -> None:
        self.path = path.expanduser().resolve()
        self.name = self.path.name
        if not (self.path / "config.json").is_file() or not any(
            self.path.glob("model*.safetensors")
        ):
            raise ValueError(f"В папке {self.path} отсутствуют конфигурация или веса модели MLX.")
        if find_spec("mlx_lm") is None:
            raise ValueError("Для локальной модели установите mlx-lm в conda-окружение проекта.")

        self._model_and_tokenizer = None
        self._lock = Lock()

    def complete(self, system: str, user: str, *, max_tokens: int = 120) -> str:
        try:
            from mlx_lm import generate, load
            from mlx_lm.sample_utils import make_sampler
        except ImportError as error:
            raise RuntimeError(
                "MLX LM не запускается. Проверьте установку и доступ к GPU Apple Silicon."
            ) from error

        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]
        with self._lock:
            if self._model_and_tokenizer is None:
                self._model_and_tokenizer = load(str(self.path))
            model, tokenizer = self._model_and_tokenizer
            prompt = tokenizer.apply_chat_template(
                messages, tokenize=False, add_generation_prompt=True
            )
            return generate(
                model,
                tokenizer,
                prompt=prompt,
                max_tokens=max_tokens,
                sampler=make_sampler(temp=0),
            ).strip()
