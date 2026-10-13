#!/usr/bin/env python3
"""Approval bot: posts pending listings to a private review channel with
Approve/Reject buttons. Approve publishes to the public channel; Reject hides forever.
Env: DISCORD_BOT_TOKEN, REVIEW_CHANNEL_ID, optional REVIEWER_ROLE_ID, DISCORD_WEBHOOK_URL."""
import asyncio, os, time, traceback
import discord
from discord.ext import tasks
import job_bot as jb

TOKEN = os.environ["DISCORD_BOT_TOKEN"]
REVIEW_CHANNEL_ID = int(os.environ["REVIEW_CHANNEL_ID"])
REVIEWER_ROLE_ID = int(os.environ.get("REVIEWER_ROLE_ID") or 0)
POLL_SECONDS = int(os.environ.get("POLL_SECONDS") or 60)
CFG = jb.load_config(str(jb.CONFIG_PATH))
POSTED_MARKER = "review_msg_id"
client = discord.Client(intents=discord.Intents.default())

def log(msg): print(msg, flush=True)

def can_review(inter):
    if not REVIEWER_ROLE_ID: return True
    return any(r.id == REVIEWER_ROLE_ID for r in getattr(inter.user, "roles", []))

def buttons(uid):
    v = discord.ui.View(timeout=None)
    v.add_item(discord.ui.Button(label="Approve", style=discord.ButtonStyle.success, emoji="✅", custom_id=f"approve:{uid}"))
    v.add_item(discord.ui.Button(label="Reject", style=discord.ButtonStyle.danger, emoji="❌", custom_id=f"reject:{uid}"))
    return v

def build_embed(p):
    e = discord.Embed(title=f"{p['title']} — {p['company']}"[:256], url=p["url"],
                      description=(p.get("description") or "")[:400], color=0xFEE75C)
    if p.get("location"): e.add_field(name="Location", value=p["location"][:1024], inline=True)
    if p.get("source"): e.add_field(name="Source", value=p["source"][:1024], inline=True)
    e.set_footer(text="Awaiting review")
    return e

def approve(uid):
    pending = jb.load_pending()
    item = next((p for p in pending if p["uid"] == uid), None)
    if not item: return None
    job = jb.Job(**{k: item.get(k, "") for k in ("title","company","url","location","source","description","posted")})
    jb._post_jobs(CFG, [job], CFG.get("discord", {}).get("webhook_url"), "DISCORD_WEBHOOK_URL", mark_seen=True)
    jb.save_pending([p for p in pending if p["uid"] != uid])
    return item

def reject(uid):
    pending = jb.load_pending()
    item = next((p for p in pending if p["uid"] == uid), None)
    if not item: return None
    seen = jb.load_seen(); seen[uid] = time.time(); jb.save_seen(seen)
    jb.save_pending([p for p in pending if p["uid"] != uid])
    return item

@client.event
async def on_interaction(inter):
    if inter.type != discord.InteractionType.component: return
    cid = (inter.data or {}).get("custom_id", "")
    if ":" not in cid: return
    action, uid = cid.split(":", 1)
    if action not in ("approve", "reject"): return
    log(f"[click] {inter.user} -> {cid}")
    if not can_review(inter):
        await inter.response.send_message("You're not a reviewer.", ephemeral=True); return
    await inter.response.defer()
    try:
        if action == "approve":
            item = await asyncio.to_thread(approve, uid); note = f"✅ Approved by {inter.user.display_name} — posted."
        else:
            item = await asyncio.to_thread(reject, uid); note = f"❌ Rejected by {inter.user.display_name}."
        if item is None: note = "⚠️ Already handled."
    except Exception as e:
        traceback.print_exc(); note = f"⚠️ Error: {e}"
    try:
        embed = inter.message.embeds[0]; embed.set_footer(text=note)
        await inter.message.edit(embed=embed, view=None)
    except Exception:
        traceback.print_exc()
    log(f"[done] {cid}: {note}")

@tasks.loop(seconds=POLL_SECONDS)
async def poll_pending():
    channel = client.get_channel(REVIEW_CHANNEL_ID)
    if channel is None:
        try: channel = await client.fetch_channel(REVIEW_CHANNEL_ID)
        except Exception as e:
            log(f"[error] can't access review channel {REVIEW_CHANNEL_ID}: {e}"); return
    pending = jb.load_pending(); changed = False
    for p in pending:
        if p.get("status", "pending") != "pending" or p.get(POSTED_MARKER): continue
        try: msg = await channel.send(embed=build_embed(p), view=buttons(p["uid"]))
        except Exception as e:
            log(f"[error] posting {p['title']!r}: {e}"); continue
        p[POSTED_MARKER] = msg.id; changed = True
        log(f"[posted] {p['title']} — {p['company']}")
        await asyncio.sleep(1)
    if changed: jb.save_pending(pending)

@client.event
async def on_ready():
    if not poll_pending.is_running(): poll_pending.start()
    log(f"Logged in as {client.user}. Watching pending.json every {POLL_SECONDS}s.")

client.run(TOKEN)
