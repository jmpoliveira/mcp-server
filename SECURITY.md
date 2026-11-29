# Security Policy

This project is a demonstration MCP server. In its default mode (`AUTH_MODE=none`) it serves
mock data without authentication and is not meant to be exposed to the internet. `AUTH_MODE=entra`
adds Microsoft Entra ID authentication (see the README and ADR 0001).

## Supported versions

Only the latest release on the `main` branch receives fixes.

## Reporting a vulnerability

Please do not open a public issue for security problems.

Use GitHub's private reporting instead: open the **Security** tab of this repository and
choose **Report a vulnerability**. Include the affected version or commit, the steps to
reproduce, and the impact you expect.

You can expect an acknowledgement within a few days. This is a personal project maintained
on a best-effort basis, so fixes have no guaranteed timeline.