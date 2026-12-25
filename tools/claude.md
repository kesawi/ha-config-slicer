# Using Claude to update Home Assistant and Git

The scripts work without AI. With two connections, Claude can also edit Home Assistant (HA)
and keep the repository in step. Menus change, so check the linked docs.

## Before you start

- Claude Code, which needs a paid Claude plan or a Claude Console account billed for API use.
  See [Without a paid plan](#without-a-paid-plan).
- A recent HA backup.
- A **private** GitHub repository set up as described in [README.md](README.md).

## Choose local or cloud

| | Local | Cloud |
|---|---|---|
| Claude runs on | Your computer | Anthropic's servers |
| HA address | LAN, plain HTTP is enough | Public HTTPS |
| Git | Your local clone | GitHub connection |

Local is simpler and does not expose HA to the internet.

## 1. Connect Claude to Home Assistant

Use [ha-mcp](https://github.com/homeassistant-ai/ha-mcp), a community MCP server that can
edit automations, scripts and helpers. HA's
[built-in MCP server](https://www.home-assistant.io/integrations/mcp_server/) is aimed at
controlling devices rather than editing configuration.

Install ha-mcp in HA by following its README, then use one of the options below.

### Option A: local

These steps are for the ha-mcp app (add-on). Copy the exact connection address from the app
logs. It looks like `http://<ha-address>:9583/private_<secret>`. The
[app docs](https://github.com/homeassistant-ai/ha-mcp/blob/master/homeassistant-addon/DOCS.md)
have current instructions.

**Claude Code on your computer** (use this to run the scripts and Git). In a macOS or Linux
shell:

```bash
claude mcp add-json home-assistant '{"type": "http", "url": "<connection address>"}'
```

Restart Claude Code, then start it in your local clone of the config repository. It uses
your computer's Git, so you can skip section 2.

**Claude Desktop** (for chatting with HA). It needs Node.js. Add this to
`claude_desktop_config.json` and restart. Remove `--allow-http` if the address is HTTPS.

```json
{
  "mcpServers": {
    "home-assistant": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "<connection address>", "--allow-http"]
    }
  }
}
```

Over plain HTTP the secret path is the only protection, so use this on a trusted network.

### Option B: cloud (web and mobile)

1. Make it reachable over HTTPS (for example Nabu Casa, a reverse proxy or a Cloudflare
   Tunnel). Cloud Claude cannot reach a LAN-only address.
2. In Claude, open **Customize > Connectors**, add a custom connector and paste the ha-mcp
   connection address.
3. Test with a read-only question, such as "list my disabled automations".

**Treat the connection address like a password.** Never commit it or post it. This access
can change your home, so keep tool approvals on for anything that writes.

## 2. Connect Claude to GitHub (cloud only)

Open [claude.ai/code](https://claude.ai/code), connect GitHub and give it access to your
config repository only. See the
[quickstart](https://code.claude.com/docs/en/web-quickstart).

## 3. Suggested rules for Claude

These are suggestions only. Add, change or remove rules to suit your setup and how much you
want Claude to do on its own. Save your version as `CLAUDE.md` in the root of your **config**
repository:

```markdown
# Rules (suggested - customise to suit)

- This repository mirrors production Home Assistant. Read tools/README.md first.
- Pull current config from HA before editing. Never work from an old copy.
- Before changing anything, check what else it affects and tell me.
- Show the proposed change and wait for my approval before writing to HA.
- After a change, run a config check and reload, then confirm it behaves.
- Update the repository to match, run tools/check.py and show me the diff.
- Never commit or push until I say go.
- Never store or print passwords, keys or connection addresses.
```

## 4. Day-to-day use

**Change HA:** describe what you want. Review the proposal, approve it, test it, then ask
Claude to update the repository.

**Refresh the repository:** download the files listed in [README.md](README.md). Attach them
to a cloud session, or give local Claude Code the folder path, and ask Claude to run a
refresh. Claude can read automation states and
helpers over the HA connection.

## Without a paid plan

The free plan does not include Claude Code, so Claude cannot run this whole workflow.

- Claude can still connect to HA through ha-mcp (Claude Desktop, or one custom connector).
- Run the scripts yourself, then review and commit with Git. They only need Python and PyYAML.

## Gotchas

- **Variable order:** writing an automation or script through the HA config tool can sort
  `variables:` alphabetically. If one variable depends on another, split them into
  consecutive `variables:` steps or paste the change into the HA editor yourself.
- **Not everything reloads.** Some changes need an HA restart.
- **Review every diff.** Redaction is pattern-based.
