import json
import os
import random
import re
import time

import discord
from discord.ext import commands

# ====================== config ======================
PREFIX = ","
OWNER_ID = 402746365089677322          # Discord user ID of the bot owner
START_TIME = time.time()
DATA_PATH = os.getenv("DATA_PATH", "replock_data.json")   # sentences + whitelist (use a volume path to keep it)
TAG = "[replock]"                       # always shown in the webhook name so it never passes for the member
MIN_LOCK, MAX_LOCK, DEFAULT_LOCK = 10, 15 * 60, 5 * 60   # seconds

# theme: everything is black and grey
BLACK = discord.Color(0x0B0B0C)
GREY = discord.Color(0x4B4E54)
SUCCESS_COLOR = discord.Color(0x43B581)   # green bar
WARN_COLOR = discord.Color(0xFAA61A)      # yellow bar

# ====================== bot ======================
intents = discord.Intents.default()
intents.message_content = True   # enable "Message Content Intent" in the dev portal
bot = commands.Bot(
    command_prefix=PREFIX,
    intents=intents,
    help_command=None,
    case_insensitive=True,
    max_messages=None,
    activity=discord.Activity(type=discord.ActivityType.watching, name="the void \U0001f5a4"),
    allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=True),
)

# ====================== theme helpers ======================
_KEEP = re.compile(r"(`[^`]*`|<[^>]+>|https?://\S+)")


def goth(text):
    """lowercase everything except code spans, <mentions/timestamps/emojis> and links."""
    if not text:
        return text
    return "".join(p if _KEEP.fullmatch(p) else p.lower() for p in _KEEP.split(text))


def emb(text=None, *, title=None, color=None):
    """Every message the bot sends is an embed in the black/grey theme."""
    return discord.Embed(title=goth(title), description=goth(text), color=color or BLACK)


async def say(ctx, text, *, title=None, color=None, kind="ok"):
    """Reply embed. With no title/colour: a green check or yellow warning, then '@user: message'.
    kind is "ok", "warn" or "plain"."""
    if title is None and color is None and kind != "plain":
        icon, color = ("\u26a0\ufe0f", WARN_COLOR) if kind == "warn" else ("\u2705", SUCCESS_COLOR)
        text = f"{icon} {ctx.author.mention}: {text}"
    return await ctx.send(embed=emb(text, title=title, color=color))


def is_bot_owner():
    """Use as @is_bot_owner() on commands only you may run."""
    async def predicate(ctx):
        if ctx.author.id == OWNER_ID:
            return True
        raise commands.NotOwner()
    return commands.check(predicate)


# ====================== commands ======================
@bot.command(name="ping")
async def ping(ctx):
    """,ping -> is the bot alive? shows latency and uptime"""
    up = int(time.time() - START_TIME)
    h, rem = divmod(up, 3600)
    m, s = divmod(rem, 60)
    embed = emb(
        f"latency: `{round(bot.latency * 1000)} ms`\nuptime: `{h}h {m}m {s}s`",
        title="\U0001f5a4 pong",
        color=BLACK,
    )
    await ctx.send(embed=embed)


# --- add new commands below, same pattern: ---
# @bot.command(name="hello")
# async def hello(ctx):
#     await say(ctx, "hello from the void")
#
# owner-only version: add @is_bot_owner() under @bot.command(...)


# ====================== storage ======================
def load_data():
    try:
        with open(DATA_PATH, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    data.setdefault("sentences", {})   # guild id -> [text, ...]
    data.setdefault("whitelist", {})   # guild id -> [user id, ...]
    return data


def save_data():
    tmp = DATA_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(DATA, f, ensure_ascii=True)
    os.replace(tmp, DATA_PATH)


DATA = load_data()
locks = {}            # (guild id, user id) -> unix time the lock ends
hooks = {}            # channel id -> webhook


def is_staff(guild_id, user_id):
    return user_id == OWNER_ID or user_id in DATA["whitelist"].get(str(guild_id), [])


def staff_only():
    """Owner and whitelisted people only (whitelist is managed with ,whitelist)."""
    async def predicate(ctx):
        if ctx.guild and is_staff(ctx.guild.id, ctx.author.id):
            return True
        raise commands.CheckFailure("staff only")
    return commands.check(predicate)


def parse_duration(text):
    """'10s', '5m', '90' (seconds) -> seconds, or None."""
    m = re.fullmatch(r"(\d+)\s*([sm]?)", (text or "").strip().lower())
    if not m:
        return None
    n = int(m.group(1))
    return n * 60 if m.group(2) == "m" else n


def fmt_duration(sec):
    return f"{sec // 60}m {sec % 60}s" if sec >= 60 and sec % 60 else (f"{sec // 60}m" if sec >= 60 else f"{sec}s")


# ====================== replock ======================
@bot.group(name="replock", invoke_without_command=True)
@commands.guild_only()
@staff_only()
async def replock(ctx, member: discord.Member = None, duration: str = None):
    """,replock @user [10s-15m] -> delete their messages and answer with your saved sentences (owner + whitelist)"""
    if member is None:
        return await say(ctx, f"usage: `{PREFIX}replock @user [10s-15m]`. other: `{PREFIX}replock add <text>`, "
                              f"`list`, `remove <number>`, `off @user`", kind="warn")
    if member.bot or member.id == OWNER_ID:
        return await say(ctx, "i can't lock that account.", kind="warn")
    sec = DEFAULT_LOCK if duration is None else parse_duration(duration)
    if sec is None or not MIN_LOCK <= sec <= MAX_LOCK:
        return await say(ctx, "time must be between `10s` and `15m`, like `30s` or `10m`.", kind="warn")
    if not DATA["sentences"].get(str(ctx.guild.id)):
        return await say(ctx, f"no sentences saved yet. add one with `{PREFIX}replock add <text>`.", kind="warn")
    locks[(ctx.guild.id, member.id)] = time.time() + sec
    await say(ctx, f"replock on {member.mention} for **{fmt_duration(sec)}**.")


@replock.command(name="add")
@staff_only()
async def replock_add(ctx, *, text: str):
    """,replock add <text> -> save a sentence for replock"""
    text = text.strip()
    if not text or len(text) > 500:
        return await say(ctx, "text must be 1 to 500 characters.", kind="warn")
    items = DATA["sentences"].setdefault(str(ctx.guild.id), [])
    if len(items) >= 100:
        return await say(ctx, "you already have 100 sentences. remove some first.", kind="warn")
    items.append(text)
    save_data()
    await say(ctx, f"added as **#{len(items)}**.")


@bot.command(name="add")
@commands.guild_only()
@staff_only()
async def add_alias(ctx, what: str, *, text: str):
    """,add replock <text> -> same as ,replock add <text>"""
    if what.lower() != "replock":
        return await say(ctx, f"usage: `{PREFIX}add replock <text>`", kind="warn")
    await replock_add(ctx, text=text)


@replock.command(name="list")
@staff_only()
async def replock_list(ctx):
    """,replock list -> saved sentences"""
    items = DATA["sentences"].get(str(ctx.guild.id), [])
    if not items:
        return await say(ctx, "no sentences saved yet.", kind="warn")
    lines = [f"**{i}.** {t[:150]}" for i, t in enumerate(items, 1)]
    await ctx.send(embed=emb("\n".join(lines)[:4000], title="replock sentences", color=GREY))


@replock.command(name="remove", aliases=["rm", "delete"])
@staff_only()
async def replock_remove(ctx, number: int):
    """,replock remove <number> -> delete a saved sentence"""
    items = DATA["sentences"].get(str(ctx.guild.id), [])
    if not 1 <= number <= len(items):
        return await say(ctx, "no sentence with that number. see `,replock list`.", kind="warn")
    items.pop(number - 1)
    save_data()
    await say(ctx, "removed.")


@replock.command(name="off", aliases=["stop", "unlock"])
@staff_only()
async def replock_off(ctx, member: discord.Member = None):
    """,replock off [@user] -> stop the lock on one person, or on everyone here"""
    if member is None:
        gone = [k for k in locks if k[0] == ctx.guild.id]
        for k in gone:
            locks.pop(k, None)
        return await say(ctx, f"cleared **{len(gone)}** lock{'s' if len(gone) != 1 else ''}.")
    if locks.pop((ctx.guild.id, member.id), None) is None:
        return await say(ctx, f"{member.mention} isn't locked.", kind="warn")
    await say(ctx, f"replock off for {member.mention}.")


@bot.command(name="webdel")
@commands.guild_only()
@staff_only()
async def webdel(ctx, scope: str = None):
    """,webdel [all] -> remove the webhooks this bot made (this channel, or the whole server with `all`)"""
    try:
        found = await (ctx.guild.webhooks() if scope and scope.lower() == "all" else ctx.channel.webhooks())
    except discord.Forbidden:
        return await say(ctx, "i need the **Manage Webhooks** permission.", kind="warn")
    mine = [w for w in found if w.user and w.user.id == bot.user.id]
    done = 0
    for w in mine:
        try:
            await w.delete(reason="webdel")
            done += 1
        except discord.HTTPException:
            pass
        hooks.pop(getattr(w, "channel_id", None), None)
    await say(ctx, f"removed **{done}** webhook{'s' if done != 1 else ''}.")


@bot.group(name="whitelist", invoke_without_command=True)
@commands.guild_only()
@commands.check(lambda ctx: ctx.author.id == OWNER_ID)
async def whitelist(ctx):
    """,whitelist add|remove|list @user -> who may use replock (owner only)"""
    await say(ctx, f"usage: `{PREFIX}whitelist add @user`, `remove @user`, `list`", kind="warn")


@whitelist.command(name="add")
async def whitelist_add(ctx, member: discord.Member):
    ids = DATA["whitelist"].setdefault(str(ctx.guild.id), [])
    if member.id not in ids:
        ids.append(member.id)
        save_data()
    await say(ctx, f"{member.mention} can use replock now.")


@whitelist.command(name="remove")
async def whitelist_remove(ctx, member: discord.Member):
    ids = DATA["whitelist"].setdefault(str(ctx.guild.id), [])
    if member.id in ids:
        ids.remove(member.id)
        save_data()
    await say(ctx, f"{member.mention} was removed.")


@whitelist.command(name="list")
async def whitelist_list(ctx):
    ids = DATA["whitelist"].get(str(ctx.guild.id), [])
    await say(ctx, ", ".join(f"<@{i}>" for i in ids) or "nobody is whitelisted.", kind="plain")


async def get_hook(channel):
    """One webhook per channel (threads use their parent channel's webhook)."""
    base = channel.parent if isinstance(channel, discord.Thread) else channel
    hook = hooks.get(base.id)
    if hook is None:
        for w in await base.webhooks():
            if w.user and w.user.id == bot.user.id:
                hook = w
                break
        if hook is None:
            hook = await base.create_webhook(name="replock")
        hooks[base.id] = hook
    return hook


@bot.event
async def on_message(message):
    await bot.process_commands(message)
    if message.guild is None or message.author.bot or message.content.startswith(PREFIX):
        return
    key = (message.guild.id, message.author.id)
    ends = locks.get(key)
    if ends is None:
        return
    if time.time() >= ends:
        locks.pop(key, None)
        return
    sentences = DATA["sentences"].get(str(message.guild.id))
    if not sentences:
        return
    try:
        await message.delete()
        hook = await get_hook(message.channel)
        name = f"{message.author.display_name[:60]} {TAG}"
        kwargs = {"thread": message.channel} if isinstance(message.channel, discord.Thread) else {}
        try:
            await hook.send(random.choice(sentences), username=name, avatar_url=message.author.display_avatar.url,
                            allowed_mentions=discord.AllowedMentions.none(), **kwargs)
        except discord.HTTPException:   # e.g. a display name Discord won't allow in a webhook name
            await hook.send(random.choice(sentences), username=f"user {TAG}",
                            allowed_mentions=discord.AllowedMentions.none(), **kwargs)
    except discord.NotFound:
        hooks.pop(getattr(message.channel, "id", None), None)   # webhook was deleted by hand
    except (discord.Forbidden, discord.HTTPException):
        pass   # missing Manage Messages / Manage Webhooks


# ====================== errors / startup ======================
@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.CommandOnCooldown):
        await say(ctx, f"wait **{error.retry_after:.0f}s** before using this again.", kind="warn")
    elif isinstance(error, commands.NotOwner):
        await say(ctx, "only the bot owner can use that.", kind="warn")
    elif isinstance(error, commands.MissingPermissions):
        need = ", ".join(p.replace("_", " ").title() for p in error.missing_permissions)
        await say(ctx, f"you need the **{need}** permission to use that.", kind="warn")
    elif isinstance(error, commands.MissingRequiredArgument):
        usage = f"{PREFIX}{ctx.command.qualified_name} {ctx.command.signature}".strip()
        await say(ctx, f"missing `{error.param.name}`. usage: `{usage}`", kind="warn")
    elif isinstance(error, commands.BadArgument):
        await say(ctx, f"usage problem: {error}", kind="warn")
    elif isinstance(error, (commands.CommandNotFound, commands.NoPrivateMessage, commands.CheckFailure)):
        pass
    else:
        import traceback
        original = getattr(error, "original", error)
        traceback.print_exception(type(original), original, original.__traceback__)
        try:
            await say(ctx, "something went wrong, try again in a moment.", kind="warn")
        except discord.HTTPException:
            pass


@bot.event
async def on_ready():
    print(f"Logged in as {bot.user}")


if __name__ == "__main__":
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        raise RuntimeError("DISCORD_TOKEN is not set")
    bot.run(token.strip())
