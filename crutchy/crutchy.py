from typing import Dict, Literal, Optional, Tuple
from urllib.parse import quote, urlparse
import asyncio
import logging
import time

import aiohttp
import discord
from redbot.core import app_commands, commands

logger = logging.getLogger(__name__)

COOLDOWN_SECONDS = 3.0
MAX_USER_LENGTH = 100
MAX_DESC_LENGTH = 300
MAX_URL_LENGTH = 1450

ActionType = Literal[
    "angry",
    "bite",
    "blush",
    "comfy",
    "cry",
    "cuddle",
    "dance",
    "fluff",
    "hug",
    "kiss",
    "lay",
    "lick",
    "neko",
    "pat",
    "poke",
    "pout",
    "slap",
    "smile",
    "tail",
    "tickle",
]

ImageType = Literal[
    "eevee-gif",
    "eevee-img",
    "holo",
    "kitsune",
    "neko-img",
    "okami",
    "senko",
    "shiro",
]

SFW_GIFS = {
    "angry": ("is angry!", "is angry at {target}!"),
    "bite": ("gives a yummy nom", "gives {target} a yummy nom"),
    "blush": ("blushes!", "blushes at {target}!"),
    "comfy": ("is feeling comfy", "gets comfy with {target}"),
    "cry": ("is crying", "cries on {target}'s shoulder"),
    "cuddle": ("wants a cuddle", "gives {target} a cuddle"),
    "dance": ("starts dancing!", "dances with {target}!"),
    "fluff": ("is feeling fluffy", "fluffs {target}"),
    "hug": ("sends out hugs", "gives {target} a hug"),
    "kiss": ("sends out kisses", "gives {target} a kiss"),
    "lay": ("lays down to rest", "lays down with {target}"),
    "lick": ("sends a lick", "gives {target} a lick"),
    "neko": ("shares a neko", "gives {target} a neko"),
    "pat": ("gives headpats", "gives {target} a pat"),
    "poke": ("pokes around", "gives {target} a poke"),
    "pout": ("pouts!", "pouts at {target}!"),
    "slap": ("slaps the air", "gives {target} a slap"),
    "smile": ("smiles warmly", "smiles at {target}"),
    "tail": ("wags their tail!", "wags their tail at {target}!"),
    "tickle": ("looks ready to tickle someone", "gives {target} a tickle"),
}

SFW_IMAGES = {
    "eevee-gif": ("eevee", "gif", "an Eevee"),
    "eevee-img": ("eevee", "img", "an Eevee"),
    "holo": ("holo", "img", "Holo"),
    "kitsune": ("kitsune", "img", "a kitsune"),
    "neko-img": ("neko", "img", "a neko"),
    "okami": ("okami", "img", "Okami"),
    "senko": ("senko", "img", "Senko"),
    "shiro": ("shiro", "img", "Shiro"),
}


class Crutchy(commands.Cog):
    """Send love to other members of the server with hugs, kisses, images, etc."""

    def __init__(self):
        self.session: Optional[aiohttp.ClientSession] = None
        self._cooldowns: Dict[int, float] = {}

    async def cog_unload(self) -> None:
        if self.session and not self.session.closed:
            await self.session.close()

    async def red_get_data_for_user(self, *, user_id: int):
        return {}

    async def red_delete_data_for_user(self, *, requester, user_id: int) -> None:
        pass

    def normalize_text(self, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = " ".join(value.split())
        return cleaned or None

    async def validate_inputs(
        self,
        ctx,
        user: Optional[str],
        custom_desc: Optional[str] = None,
    ) -> Tuple[bool, Optional[str], Optional[str]]:
        user = self.normalize_text(user)
        custom_desc = self.normalize_text(custom_desc)
        if user and len(user) > MAX_USER_LENGTH:
            await ctx.send(
                f"Please keep `user` to {MAX_USER_LENGTH} characters or fewer.",
                ephemeral=ctx.interaction is not None,
            )
            return False, None, None
        if custom_desc and len(custom_desc) > MAX_DESC_LENGTH:
            await ctx.send(
                f"Please keep `description` to {MAX_DESC_LENGTH} characters or fewer.",
                ephemeral=ctx.interaction is not None,
            )
            return False, None, None
        return True, user, custom_desc

    async def check_cooldown(self, ctx) -> bool:
        now = time.monotonic()
        expires_at = self._cooldowns.get(ctx.author.id, 0.0)
        if now < expires_at:
            retry_after = expires_at - now
            await ctx.send(
                f"Slow down! Try again in {retry_after:.1f}s.",
                ephemeral=ctx.interaction is not None,
            )
            return False
        if len(self._cooldowns) > 1000:
            self._cooldowns = {uid: ts for uid, ts in self._cooldowns.items() if ts > now}
        self._cooldowns[ctx.author.id] = now + COOLDOWN_SECONDS
        return True

    async def fetch_url(self, url: str):
        if self.session is None or self.session.closed:
            self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10))

        try:
            async with self.session.get(url) as resp:
                if resp.status != 200:
                    logger.error(f"Failed to fetch {url}. Status code: {resp.status}")
                    return None
                return await resp.json()
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
            logger.error(f"Failed to fetch or parse {url}: {e}")
            return None

    async def purrbotApi(self, topic: str, media_type: str = "gif") -> Optional[str]:
        safe_topic = quote(topic.strip().lower(), safe="")
        url = f"https://api.purrbot.site/v2/img/sfw/{safe_topic}/{media_type}"
        req = await self.fetch_url(url)
        if not isinstance(req, dict) or req.get("error"):
            return None
        link = req.get("link")
        if not isinstance(link, str) or len(link) > MAX_URL_LENGTH or any(ch.isspace() for ch in link):
            return None
        parsed = urlparse(link)
        if parsed.scheme not in ("https", "http") or not parsed.netloc:
            return None
        return link

    async def send_error(self, ctx, message: str):
        if ctx.interaction is not None and ctx.interaction.response.is_done():
            try:
                await ctx.interaction.delete_original_response()
            except discord.HTTPException:
                pass
            try:
                return await ctx.interaction.followup.send(message, ephemeral=True)
            except discord.HTTPException as e:
                logger.warning(f"Failed to send ephemeral error followup: {e}")
                return None
        return await ctx.send(message, ephemeral=ctx.interaction is not None)

    async def send_embed(self, ctx, message: str, img_url: Optional[str]):
        if not img_url:
            return await self.send_error(ctx, "Couldn't fetch an image right now. Please try again.")

        allowed = discord.AllowedMentions.none()
        can_embed = (
            ctx.interaction is not None
            or ctx.guild is None
            or ctx.channel.permissions_for(ctx.guild.me).embed_links
        )

        if can_embed:
            botcolor = await ctx.embed_colour()
            e = discord.Embed(color=botcolor, description=message)
            e.set_image(url=img_url)
            e.set_footer(text="Made with PurrBot API")
            return await ctx.send(embed=e, allowed_mentions=allowed)

        return await ctx.send(
            f"{message}\n{img_url}\n_Made with PurrBot API_",
            allowed_mentions=allowed,
        )

    async def send_action(
        self,
        ctx,
        action: str,
        user: Optional[str] = None,
        custom_desc: Optional[str] = None,
    ):
        valid, user, custom_desc = await self.validate_inputs(ctx, user, custom_desc)
        if not valid:
            return
        if not await self.check_cooldown(ctx):
            return
        if ctx.interaction is not None and not ctx.interaction.response.is_done():
            await ctx.defer()

        src = await self.purrbotApi(action, media_type="gif")
        if custom_desc:
            if user:
                msg = f"**{ctx.author.mention}** gives **{user}** a {custom_desc}"
            else:
                msg = f"**{ctx.author.mention}** {custom_desc}"
        else:
            solo_tpl, target_tpl = SFW_GIFS[action]
            body = target_tpl.format(target=f"**{user}**") if user else solo_tpl
            msg = f"**{ctx.author.mention}** {body}"
        await self.send_embed(ctx, msg, src)

    async def send_image(self, ctx, key: str, user: Optional[str] = None):
        valid, user, _ = await self.validate_inputs(ctx, user)
        if not valid:
            return
        if not await self.check_cooldown(ctx):
            return
        if ctx.interaction is not None and not ctx.interaction.response.is_done():
            await ctx.defer()

        topic, media_type, label = SFW_IMAGES[key]
        src = await self.purrbotApi(topic, media_type=media_type)
        if user:
            msg = f"**{ctx.author.mention}** sends **{user}** {label}"
        else:
            msg = f"**{ctx.author.mention}** shares {label}"
        await self.send_embed(ctx, msg, src)

    @commands.hybrid_command(name="crutchy")
    @app_commands.describe(
        action="Choose an SFW reaction GIF",
        user="Member or text to direct it at (optional)",
        description="Custom message  (user gives a 'your message')",
    )
    async def crutchy_main(
        self,
        ctx,
        action: ActionType,
        user: Optional[str] = None,
        *,
        description: Optional[str] = None,
    ):
        """Send an SFW reaction GIF to someone (or yourself)!

        For prefix usage, wrap multi-word `user` names in quotes if you also add a `description`.
        Example: `[p]crutchy hug "@Alex and @Sam" big hug`"""
        await self.send_action(ctx, action, user=user, custom_desc=description)

    @commands.hybrid_command(name="crutchyimg")
    @app_commands.describe(
        image="Choose an SFW image or Eevee GIF",
        user="Member or text to send it to (optional)",
    )
    async def crutchy_img(
        self,
        ctx,
        image: ImageType,
        *,
        user: Optional[str] = None,
    ):
        """Send an SFW image or Eevee GIF from PurrBot"""
        await self.send_image(ctx, image, user=user)

    @commands.command(name="angry")
    async def crutchy_angry(self, ctx, *, user: Optional[str] = None):
        """Send an angry GIF"""
        await self.send_action(ctx, "angry", user=user)

    @commands.command(name="blush")
    async def crutchy_blush(self, ctx, *, user: Optional[str] = None):
        """Send a blush GIF"""
        await self.send_action(ctx, "blush", user=user)

    @commands.command(name="comfy")
    async def crutchy_comfy(self, ctx, *, user: Optional[str] = None):
        """Send a comfy GIF"""
        await self.send_action(ctx, "comfy", user=user)

    @commands.command(name="cry")
    async def crutchy_cry(self, ctx, *, user: Optional[str] = None):
        """Send a cry GIF"""
        await self.send_action(ctx, "cry", user=user)

    @commands.command(name="cuddle")
    async def crutchy_cuddle(self, ctx, *, user: Optional[str] = None):
        """Send a cuddle GIF"""
        await self.send_action(ctx, "cuddle", user=user)

    @commands.command(name="dance")
    async def crutchy_dance(self, ctx, *, user: Optional[str] = None):
        """Send a dance GIF"""
        await self.send_action(ctx, "dance", user=user)

    @commands.command(name="fluff")
    async def crutchy_fluff(self, ctx, *, user: Optional[str] = None):
        """Send a fluff GIF"""
        await self.send_action(ctx, "fluff", user=user)

    @commands.command(name="hugs", aliases=["hug"])
    async def crutchy_hug(self, ctx, *, user: Optional[str] = None):
        """Send a hug GIF"""
        await self.send_action(ctx, "hug", user=user)

    @commands.command(name="kiss")
    async def crutchy_kiss(self, ctx, *, user: Optional[str] = None):
        """Send a kiss GIF"""
        await self.send_action(ctx, "kiss", user=user)

    @commands.command(name="lay")
    async def crutchy_lay(self, ctx, *, user: Optional[str] = None):
        """Send a lay GIF"""
        await self.send_action(ctx, "lay", user=user)

    @commands.command(name="lick")
    async def crutchy_lick(self, ctx, *, user: Optional[str] = None):
        """Send a lick GIF"""
        await self.send_action(ctx, "lick", user=user)

    @commands.command(name="neko")
    async def crutchy_neko(self, ctx, *, user: Optional[str] = None):
        """Send a neko GIF"""
        await self.send_action(ctx, "neko", user=user)

    @commands.command(name="nom", aliases=["bite"])
    async def crutchy_nom(self, ctx, *, user: Optional[str] = None):
        """Send a nom/bite GIF"""
        await self.send_action(ctx, "bite", user=user)

    @commands.command(name="pat")
    async def crutchy_pat(self, ctx, *, user: Optional[str] = None):
        """Send a pat GIF"""
        await self.send_action(ctx, "pat", user=user)

    @commands.command(name="poke")
    async def crutchy_poke(self, ctx, *, user: Optional[str] = None):
        """Send a poke GIF"""
        await self.send_action(ctx, "poke", user=user)

    @commands.command(name="pout")
    async def crutchy_pout(self, ctx, *, user: Optional[str] = None):
        """Send a pout GIF"""
        await self.send_action(ctx, "pout", user=user)

    @commands.command(name="slap")
    async def crutchy_slap(self, ctx, *, user: Optional[str] = None):
        """Send a slap GIF"""
        await self.send_action(ctx, "slap", user=user)

    @commands.command(name="smile")
    async def crutchy_smile(self, ctx, *, user: Optional[str] = None):
        """Send a smile GIF"""
        await self.send_action(ctx, "smile", user=user)

    @commands.command(name="tail")
    async def crutchy_tail(self, ctx, *, user: Optional[str] = None):
        """Send a tail wag GIF"""
        await self.send_action(ctx, "tail", user=user)

    @commands.command(name="tickle")
    async def crutchy_tickle(self, ctx, *, user: Optional[str] = None):
        """Send a tickle GIF"""
        await self.send_action(ctx, "tickle", user=user)

    @commands.command(name="eevee")
    async def crutchy_eevee(self, ctx, *, user: Optional[str] = None):
        """Send an Eevee GIF"""
        await self.send_image(ctx, "eevee-gif", user=user)

    @commands.command(name="eeveeimg")
    async def crutchy_eeveeimg(self, ctx, *, user: Optional[str] = None):
        """Send an Eevee image"""
        await self.send_image(ctx, "eevee-img", user=user)

    @commands.command(name="holo")
    async def crutchy_holo(self, ctx, *, user: Optional[str] = None):
        """Send a Holo image"""
        await self.send_image(ctx, "holo", user=user)

    @commands.command(name="kitsune")
    async def crutchy_kitsune(self, ctx, *, user: Optional[str] = None):
        """Send a kitsune image"""
        await self.send_image(ctx, "kitsune", user=user)

    @commands.command(name="nekoimg")
    async def crutchy_nekoimg(self, ctx, *, user: Optional[str] = None):
        """Send a neko image"""
        await self.send_image(ctx, "neko-img", user=user)

    @commands.command(name="okami")
    async def crutchy_okami(self, ctx, *, user: Optional[str] = None):
        """Send an Okami image"""
        await self.send_image(ctx, "okami", user=user)

    @commands.command(name="senko")
    async def crutchy_senko(self, ctx, *, user: Optional[str] = None):
        """Send a Senko image"""
        await self.send_image(ctx, "senko", user=user)

    @commands.command(name="shiro")
    async def crutchy_shiro(self, ctx, *, user: Optional[str] = None):
        """Send a Shiro image"""
        await self.send_image(ctx, "shiro", user=user)
