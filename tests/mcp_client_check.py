"""실행 중인 서버에 MCP로 붙어 도구 목록과 핵심 호출을 확인한다. 사용: python tests/mcp_client_check.py http://localhost:8000/mcp"""
import asyncio, json, sys
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

URL = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000/mcp"


async def main():
    async with streamablehttp_client(URL) as (r, w, _):
        async with ClientSession(r, w) as s:
            await s.initialize()
            tools = [t.name for t in (await s.list_tools()).tools]
            print("tools:", tools)
            kbs = json.loads((await s.call_tool("list_kbs", {})).content[0].text)
            print("kbs:", [k["kb_id"] for k in kbs["kbs"]])
            res = await s.call_tool("review_call", {"kb_id": "shop", "speaker": "human", "transcript": "고객: 반품 며칠까지 돼요?\n상담원: 반품은 7일 이내에 신청하시면 됩니다."})
            data = json.loads(res.content[0].text)
            print("overall:", data["overall"], data["reason_codes"])
            assert data["overall"] == "fail" and "OUTDATED_VERSION" in data["reason_codes"]
            cu = json.loads((await s.call_tool("check_utterance", {"kb_id": "cafe", "utterance": "내년부터 오전 11시에 엽니다.", "speaker": "ai"})).content[0].text)
            print("check_utterance:", cu["overall"], cu["reason_codes"])
            assert cu["overall"] == "fail" and "UNCONFIRMED_AS_FACT" in cu["reason_codes"]
            print("OK")

asyncio.run(main())
