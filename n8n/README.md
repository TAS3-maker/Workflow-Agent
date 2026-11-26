# Optional n8n connection

The assistant sends a JSON POST to the `N8N_WEBHOOK_URL` you configure. The payload is:

```json
{
  "workflow": "short workflow name",
  "query": "original request text",
  "parameters": {}
}
```

In n8n, create a **Webhook** trigger, set its HTTP method to `POST`, add the workflow nodes you need, and activate the workflow. Copy the production webhook URL into `.env`. Start with a harmless test workflow (for example, return a fixed response). Add Gmail, Calendar, Sheets, or messaging credentials through n8n's credential manager; never put tokens in this project or in spoken prompts.

The assistant asks for spoken confirmation when the workflow name or parameter text suggests sending, calling, deleting, or payment. Treat this as a useful safety gate, not a substitute for designing the n8n flow carefully. For higher assurance, add a second approval step inside n8n before connecting consequential services.
