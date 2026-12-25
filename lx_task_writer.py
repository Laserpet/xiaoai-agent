"""Disposable, tool-free Hermes session for standalone drafts."""
import contextlib
import logging
import os
from pathlib import Path
import sys
import tempfile
import uuid


def write(question):
    import json
    from voice_hermes import CONF, GO_MODEL, credential
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["HERMES_HOME"] = os.environ["HOME"] = tmp
        (Path(tmp)/"config.yaml").write_text(json.dumps(CONF))
        from run_agent import AIAgent
        agent = AIAgent(api_key=credential("go.key"), base_url="https://opencode.ai/inference/go/openai/v1",
            model=GO_MODEL, provider="opencode-go", api_mode="chat_completions", enabled_toolsets=[],
            quiet_mode=True, skip_context_files=True, skip_memory=True, skip_background_review=True,
            session_id="ses_"+uuid.uuid4().hex, max_iterations=2, max_tokens=6144,
            request_overrides={"extra_body":{"thinking":{"type":"enabled"},"reasoning_effort":"max"}},
            run_budget_seconds=55, ephemeral_system_prompt=(
                "你是 Hermes 的独立草稿助手，只根据本轮文字整理、分析或撰写内容。用简洁的中文，最多五百字。"
                "无工具、无记忆、无实时数据。不得声称执行过任何操作。不要包含隐私、链接、账户或凭据。"
                "不要编造未提供的经历或事实。资料不足时说明缺少什么。只给最终文本，不输出思考过程。"))
        agent._persist_disabled = True
        if agent.valid_tool_names or agent.tools:
            raise RuntimeError("tool scope")
        result = agent.run_conversation(question, conversation_history=[])
        if result.get("failed") or not result.get("completed"):
            raise RuntimeError("draft failed")
        return result["final_response"].strip()


if __name__ == "__main__":
    sys.path[:0] = [str(Path(__file__).resolve().parent), "/opt/lx06-runtime/agent","/opt/lx06-runtime/site"]
    logging.disable(logging.CRITICAL)
    question = sys.stdin.read(513)
    import json
    with open(os.devnull,"w") as null, contextlib.redirect_stdout(null), contextlib.redirect_stderr(null):
        sys.__stdout__ = null
        result = write(question)
    print(json.dumps(result,ensure_ascii=False))
