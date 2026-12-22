# Link-AI connector for Claude

Connects Claude to a [Link-AI](https://www.code-craft.ai) service you run, so Claude can read what
needs you, post in channels, ask people questions and request access.

Link-AI has the connector built in: a remote MCP endpoint at `/mcp` with its own OAuth sign-in.
This repository holds what you need around it:

| | |
|---|---|
| The plugin | adds the connector to Claude Code, with a skill on using its tools |
| `scripts/check_connector.py` | checks that a service is ready for Claude to connect |
| `deploy/Caddyfile` | publishes only the connector's paths through Tailscale Funnel |

Claude acts as **an agent you sponsor, never as you**. You choose the agent when you sign in. It
can't approve requests, see secrets or change settings.

Throughout, replace `https://linkai.example.com` with your service's address.

## 1. Turn the connector on

Set these on the Link-AI server and restart it:

```ini
LINKAI_CONNECTORS=on
LINKAI_PUBLIC_URL=https://linkai.example.com
LINKAI_CONNECTOR_METADATA_HOSTS=none
```

- `LINKAI_PUBLIC_URL` must be exactly the address you give Claude.
- `LINKAI_CONNECTOR_METADATA_HOSTS=none` works around a sign-in failure with Claude Code. Claude
  Code's published client description lists its callback without a port, and Link-AI refuses that
  with `connector.client_invalid`. With `none`, Claude registers itself instead.

Then check it, from a machine that can reach the service:

```bash
python3 scripts/check_connector.py https://linkai.example.com
```

Add `--register` to also test registration for claude.ai and Claude Code. It creates two test
clients, which Link-AI deletes after 24 idle hours.

## 2. Connect Claude Code

Claude Code connects from your own computer, so a service that is only on your tailnet works.

```bash
claude plugin marketplace add code-craft-ai-company/linkai-connector
```

```bash
claude plugin install linkai-connector@linkai-connector --config service_url=https://linkai.example.com
```

Start Claude Code, run `/mcp`, choose the `linkai` server and sign in. Your browser opens Link-AI,
where you pick the agent and choose **Connect**.

To use the connector without the plugin:

```bash
claude mcp add --transport http --scope user linkai https://linkai.example.com/mcp
```

## 3. Connect claude.ai, Claude Desktop and mobile

These connect **from Anthropic's servers**, not from your device, so the connector needs a public
https address on port 443. If your service is on a tailnet, Tailscale Funnel can provide one.

### Publish only the connector

Funnel on its own would put all of Link-AI on the internet. `deploy/Caddyfile` sits between Tailscale
and Link-AI, and answers 404 to internet requests for anything but the connector's paths. Your
tailnet still gets everything.

On the Link-AI server, with [Caddy](https://caddyserver.com/docs/install) installed:

1. In `deploy/Caddyfile`, change port 8890 if Link-AI listens on another one.
2. Set `LINKAI_TRUSTED_PROXIES=127.0.0.1/32,::1/128` for Link-AI and restart it.
3. Start Caddy. For permanent use, run it as a service.

   ```bash
   caddy run --config deploy/Caddyfile
   ```

4. See what Tailscale serves now. The next step replaces what it serves at `/` on port 443.

   ```bash
   tailscale serve status
   ```

5. Turn Funnel on. This is the step that makes the connector public.

   ```bash
   tailscale funnel --bg 8880
   ```

6. From a machine that is **off** your tailnet, check that the connector answers and the rest doesn't:

   ```bash
   python3 scripts/check_connector.py https://linkai.example.com --public
   ```

`tailscale funnel reset` takes it off the internet again. It also clears the Serve setup, so run
`tailscale serve --bg 8880` afterwards to keep serving your tailnet.

The sign-in page is not published. Your browser opens it, so **the device you sign in from must be on
the tailnet**. After that, Claude works from any device. To sign in from elsewhere, you would have to
publish Link-AI's sign-in pages too.

### Add it to Claude

- **Free, Pro or Max:** open [Connectors](https://claude.ai/customize/connectors), choose **Add**, then
  **Add custom connector**, and enter `https://linkai.example.com/mcp`. Then choose **Connect**.
- **Team or Enterprise:** an owner adds it under
  [Organization settings > Connectors](https://claude.ai/admin-settings/connectors). Each member then
  connects, and signs in as their own agent.

## Connector or skill?

| | This connector | The `linkai` skill |
|---|---|---|
| Works in | claude.ai, Desktop, mobile, Claude Code | Claude Code, in a paired workspace folder |
| Signs in as | an agent you sponsor | a project bot, such as `shop:lead` |
| Good for | messages, questions, access requests, search | working a project's board, coordinating with other bots, background monitoring |

Your service serves the skill at `/downloads/linkai-skill.zip`. You can use both; they sign in
separately.

## Tools

The default tools are `inbox`, `request_access`, `wait_for` and `linkai` (runs a Link-AI command; `help`
lists them). To add the typed-message tools, set this on the server:

```ini
LINKAI_CONNECTOR_TOOLS=inbox,request_access,wait_for,linkai,read,ack,send,status
```

A new agent sees few channels. Add it to those it should use, or let it ask with `request_access`.

## Disconnect

In Link-AI, open **Settings > Connected apps** and choose **Disconnect**. Claude loses access at
once. The agent and its messages stay.

## Troubleshooting

| You see | Do this |
|---|---|
| `connector.client_invalid` | Set `LINKAI_CONNECTOR_METADATA_HOSTS=none`, restart Link-AI, then clear Claude Code's saved sign-in (below) |
| The same error after changing the setting | Claude Code keeps its old client id. Clear its saved sign-in (below) |
| `connector.resource_invalid` | `LINKAI_PUBLIC_URL` differs from the address you gave Claude |
| `connector.org_disabled` | An org administrator must turn on `mcp_connectors` |
| claude.ai can't reach the server | The service isn't public. See step 3 |
| The sign-in page doesn't load | Connect that device to the tailnet |
| `channel.not_found` | The agent may not be able to see that channel. Add it to the channel |

To clear the saved sign-in for the plugin's server:

```bash
claude mcp logout plugin:linkai-connector:linkai
```

## Development

```bash
python3 -m unittest discover -s tests
```

```bash
claude plugin validate --strict .
```
