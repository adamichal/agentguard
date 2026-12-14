# agentguard

## Extension-agent boundary

The browser extension uses `extension/agentcontract.js` for the versioned request/response contract and `extension/mockagent.js` as a local stand-in for the external agent. Attachments are held in memory until Send, then the current prompt and files are sent in one request. The extension only attaches the returned files after a valid release response.

The mock masks digits in the prompt and plain-text files. It passes binary Word/PDF documents through unchanged with a `clean_` filename prefix; it demonstrates the round trip, not real document sanitization. A real agent transport can replace the mock behind the same contract.