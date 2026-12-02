"""测试 .env 或系统环境变量中的大模型 API Key 连通性。"""

from dataclasses import dataclass
import os
from pathlib import Path
import time

from openai import OpenAI


@dataclass(frozen=True)
class ProviderSpec:
    """单个模型服务商的测试配置。"""

    name: str
    api_key_envs: tuple[str, ...]
    base_url_env: str
    default_base_url: str
    model_env: str
    default_model: str


PROVIDERS = (
    ProviderSpec(
        name="DeepSeek",
        api_key_envs=("DEEPSEEK_API_KEY",),
        base_url_env="DEEPSEEK_BASE_URL",
        default_base_url="https://api.deepseek.com/v1",
        model_env="DEEPSEEK_MODEL",
        default_model="deepseek-chat",
    ),
    ProviderSpec(
        name="通义千问 (Qwen)",
        api_key_envs=("QWEN_API_KEY", "DASHSCOPE_API_KEY"),
        base_url_env="QWEN_BASE_URL",
        default_base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        model_env="QWEN_MODEL",
        default_model="qwen-flash",
    ),
)


def load_dotenv(env_path: Path) -> None:
    """从 .env 文件加载环境变量，但不覆盖系统已有的同名环境变量。"""
    if not env_path.exists():
        return

    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue

        key, value = line.split("=", maxsplit=1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def mask_key(api_key: str) -> str:
    """对 API Key 做脱敏处理，仅保留首尾各 4 位字符。"""
    if len(api_key) <= 10:
        return "****"
    return f"{api_key[:4]}****{api_key[-4:]}"


def resolve_api_key(env_names: tuple[str, ...]) -> tuple[str | None, str | None]:
    """按候选环境变量名顺序查找非空 API Key，返回 (键名, 键值)。"""
    for env_name in env_names:
        value = os.getenv(env_name, "").strip()
        if value:
            return env_name, value
    return None, None


def test_provider(spec: ProviderSpec) -> bool:
    """向指定模型服务商发送一次极简请求，验证 Key 与接口是否连通。"""
    print("=" * 60)
    print(f"[{spec.name}] 开始测试...")

    key_name, api_key = resolve_api_key(spec.api_key_envs)
    base_url = os.getenv(spec.base_url_env, spec.default_base_url).strip()
    model = os.getenv(spec.model_env, spec.default_model).strip()

    if not api_key:
        expected = " 或 ".join(spec.api_key_envs)
        print(f"  [跳过/失败] 未找到 API Key，请检查是否配置了 {expected}")
        return False

    print(f"  Key 来源: {key_name} ({mask_key(api_key)})")
    print(f"  Base URL: {base_url}")
    print(f"  Model:    {model}")

    client = OpenAI(api_key=api_key, base_url=base_url, timeout=20.0)
    start = time.perf_counter()

    try:
        response = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": "请只回复 OK"}],
            max_tokens=16,
            temperature=0,
        )
    except Exception as exc:
        elapsed = time.perf_counter() - start
        print(f"  [调用失败] 耗时 {elapsed:.2f}s | {type(exc).__name__}: {exc}")
        return False

    elapsed = time.perf_counter() - start
    reply = (response.choices[0].message.content or "").strip()
    usage = response.usage
    tokens_info = (
        f"input={usage.prompt_tokens}, output={usage.completion_tokens}"
        if usage
        else "未返回用量"
    )
    print(f"  [调用成功] 耗时 {elapsed:.2f}s | 回复: {reply!r} | Token: {tokens_info}")
    return True


def main() -> None:
    """加载 .env 并依次测试已配置的模型接口。"""
    project_root = Path(__file__).resolve().parent.parent
    load_dotenv(project_root / ".env")

    results = [test_provider(spec) for spec in PROVIDERS]
    print("=" * 60)
    passed = sum(results)
    print(f"测试结束：{passed}/{len(results)} 个模型接口连通成功。")


if __name__ == "__main__":
    main()
