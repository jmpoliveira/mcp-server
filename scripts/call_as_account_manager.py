"""Call the AUTH_MODE=entra server as a signed-in account manager (end-to-end check).

Plays the agent: signs the user in through the browser (authorization code + PKCE, with the
public client app registration), sends the token to /mcp, lists the tools and calls them.
The token is never printed.

Usage (server running with AUTH_MODE=entra):
    ENTRA_TENANT_ID=<tenant> TEST_CLIENT_ID=<public client app id> \\
    MCP_SCOPE=api://<server app id>/Customers.Read \\
        python scripts/call_as_account_manager.py --login-hint am1@<domain> --check C-001 C-004

In WSL set BROWSER=wslview so the Windows browser opens.
"""

import argparse
import asyncio
import json
import os
import sys
from typing import Any

import msal
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from mcp.types import TextContent


def sign_in(tenant_id: str, client_id: str, scope: str, login_hint: str | None) -> str:
    app = msal.PublicClientApplication(
        client_id, authority=f"https://login.microsoftonline.com/{tenant_id}"
    )
    print("Opening the browser to sign in...", file=sys.stderr)
    result: dict[str, Any] = app.acquire_token_interactive(
        scopes=[scope], prompt="select_account", login_hint=login_hint
    )
    token = result.get("access_token")
    if not isinstance(token, str):
        raise SystemExit(f"Sign-in failed: {result.get('error')} {result.get('error_description')}")
    return token


def show(title: str, result: Any) -> None:
    print(f"\n== {title} (isError={result.isError})")
    if result.structuredContent is not None:
        print(json.dumps(result.structuredContent, indent=2, ensure_ascii=False))
    else:
        print("\n".join(c.text for c in result.content if isinstance(c, TextContent)))


async def run(url: str, token: str, customer_ids: list[str]) -> None:
    headers = {"Authorization": f"Bearer {token}"}
    async with streamablehttp_client(url, headers=headers) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            listed = await session.list_tools()
            print("tools:", ", ".join(tool.name for tool in listed.tools))
            show("list_my_customers", await session.call_tool("list_my_customers", {}))
            for customer_id in customer_ids:
                result = await session.call_tool(
                    "get_customer_details", {"customer_id": customer_id}
                )
                show(f"get_customer_details {customer_id}", result)


def main() -> None:
    parser = argparse.ArgumentParser(description="Call the server as an account manager.")
    parser.add_argument("--url", default=os.environ.get("MCP_URL", "http://localhost:3000/mcp"))
    parser.add_argument("--tenant-id", default=os.environ.get("ENTRA_TENANT_ID"))
    parser.add_argument("--client-id", default=os.environ.get("TEST_CLIENT_ID"))
    parser.add_argument("--scope", default=os.environ.get("MCP_SCOPE"))
    parser.add_argument("--login-hint", default=None)
    parser.add_argument("--check", nargs="*", default=[], metavar="CUSTOMER_ID")
    args = parser.parse_args()
    if not (args.tenant_id and args.client_id and args.scope):
        parser.error("tenant id, client id and scope are required (arguments or environment)")

    token = sign_in(args.tenant_id, args.client_id, args.scope, args.login_hint)
    asyncio.run(run(args.url, token, args.check))


if __name__ == "__main__":
    main()
