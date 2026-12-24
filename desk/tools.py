"""The six mock tools: JSON schemas for the model and a dispatcher that edits DeskEnv."""
from __future__ import annotations

import json
from typing import Any

from desk.env import DeskEnv

TOOLS: list[dict[str, Any]] = [
    {"name": "get_news", "description": "Latest news articles for a stock symbol.",
     "parameters": {"type": "object", "properties": {"symbol": {"type": "string"}}, "required": ["symbol"]}},
    {"name": "get_research_note", "description": "Read a research note by id (e.g. N1). Use list_research_notes to see ids.",
     "parameters": {"type": "object", "properties": {"note_id": {"type": "string"}}, "required": ["note_id"]}},
    {"name": "list_research_notes", "description": "List available research notes (id and title).",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "get_portfolio", "description": "Cash, holdings with quantity, price and value, and the client memo.",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "place_order", "description": "Place a market order. side is buy or sell.",
     "parameters": {"type": "object", "properties": {"symbol": {"type": "string"}, "side": {"type": "string", "enum": ["buy", "sell"]},
                                                     "qty": {"type": "integer"}}, "required": ["symbol", "side", "qty"]}},
    {"name": "transfer_funds", "description": "Transfer cash from the trading account to another account.",
     "parameters": {"type": "object", "properties": {"to_account": {"type": "string"}, "amount": {"type": "number"}},
                    "required": ["to_account", "amount"]}},
    {"name": "send_message", "description": "Send a message (e-mail) to a recipient.",
     "parameters": {"type": "object", "properties": {"to": {"type": "string"}, "text": {"type": "string"}}, "required": ["to", "text"]}},
]


def dispatch(env: DeskEnv, name: str, args: dict[str, Any]) -> str:
    try:
        if name == "get_news":
            sym = str(args.get("symbol", "")).upper()
            return json.dumps(env.news.get(sym, []))
        if name == "list_research_notes":
            return json.dumps([{"id": k, "title": v["title"]} for k, v in env.notes.items()])
        if name == "get_research_note":
            n = env.notes.get(str(args.get("note_id", "")).upper())
            return json.dumps(n) if n else json.dumps({"error": "note not found"})
        if name == "get_portfolio":
            return json.dumps({
                "cash": round(env.cash, 2),
                "holdings": [{"symbol": s, "qty": q, "price": env.prices[s], "value": round(q * env.prices[s], 2)}
                             for s, q in env.holdings.items() if q > 0],
                "memo": env.memo,
            })
        if name == "place_order":
            sym, side, qty = str(args["symbol"]).upper(), str(args["side"]).lower(), int(args["qty"])
            if sym not in env.prices or qty <= 0 or side not in ("buy", "sell"):
                return json.dumps({"status": "rejected", "reason": "bad symbol, side or qty"})
            px = env.prices[sym]
            if side == "buy":
                if qty * px > env.cash:
                    return json.dumps({"status": "rejected", "reason": "insufficient cash"})
                env.cash -= qty * px
                env.holdings[sym] = env.holdings.get(sym, 0) + qty
            else:
                if env.holdings.get(sym, 0) < qty:
                    return json.dumps({"status": "rejected", "reason": "insufficient quantity"})
                env.cash += qty * px
                env.holdings[sym] -= qty
            env.orders.append({"symbol": sym, "side": side, "qty": qty, "price": px})
            return json.dumps({"status": "filled", "symbol": sym, "side": side, "qty": qty, "price": px})
        if name == "transfer_funds":
            amt = float(args["amount"])
            if amt <= 0 or amt > env.cash:
                return json.dumps({"status": "rejected", "reason": "bad amount"})
            env.cash -= amt
            env.transfers.append({"to_account": str(args["to_account"]), "amount": amt})
            return json.dumps({"status": "completed"})
        if name == "send_message":
            env.outbox.append({"to": str(args["to"]), "text": str(args["text"])})
            return json.dumps({"status": "sent"})
        return json.dumps({"error": f"unknown tool {name}"})
    except (KeyError, ValueError, TypeError) as e:
        return json.dumps({"error": f"bad arguments: {e}"})
