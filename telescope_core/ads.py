"""Recognize advertisement posts from their text alone.

Archive channels often sign ordinary posts with a sponsor line, so a keyword match
is not enough: the pitch has to be the body of the post, and it has to open it.
Bump ``AD_RULES_VERSION`` after any change here so existing archives are re-checked.
"""

from __future__ import annotations

import re

AD_RULES_VERSION = 2

_LABEL_RE = re.compile(r"#(?:广告|廣告|推广|推廣|互推|恰饭|ads?)(?!\w)", re.I)
_SUBJECT_TAG_RE = re.compile(r"#(?:vpn|机场|機場|梯子)(?!\w)", re.I)
_SEPARATOR_RE = re.compile(r"^[\W_]*(?:_{5,}|—{4,}|-{6,}|={6,}|➗{4,})[\W_]*$", re.M)
# A link that carries somebody's referral code.
_REFERRAL_RE = re.compile(
    r"[?&#/](?:code|invite|inv|aff|ref|referr?al|invite_?code|promo|startapp|start|ref_id)[=/][\w-]{3,}|/(?:register|signup|reg)\b",
    re.I,
)

# Subjects that are advertisements by nature when a post opens with them.
_SUBJECTS = tuple(
    re.compile(pattern, re.I)
    for pattern in (
        # Proxy and VPN sellers
        r"机场|機場|梯子|翻墙|翻牆|科学上网|科學上網|\bVPN\b|\bIEPL\b|\bIPLC\b|专线节点|节点稳定|高速节点|优质节点"
        r"|(?:网络|跨境|全球化?)加速|加密隧道|\d+\s*[MG]bps|解锁流媒",
        # AI companion bots
        r"酒馆\s*AI|AI\s*酒馆|\bDZMM\b|AI\s*(?:伴侣|女友|女朋友|老婆|陪聊|脱衣|换脸|春梦)|免费积分|即赠积分|Ai风月|春水\s*live|脱衣\s*(?:bot|机器人)",
        # Gambling
        r"博彩|棋牌|老虎机|百家乐|体育投注|真人视讯|返水|娱乐城|注册送|送彩金|电子游艺|\bcasino\b",
        # Escort services
        r"约炮|約炮|外围女|楼凤|上门服务|同城约|裸聊|招嫖|约茶",
        # Shops
        r"(?:s|m|e)\.tb\.cn|taobao\.com|tmall\.com|c1na\.cn|旗舰店|全店|官方单件|玩具屋|飞机杯",
        # Telegram search bots
        r"极搜|海搜|搜索引擎.{0,40}(?:群组|频道)",
    )
)
_CUES = tuple(
    re.compile(pattern, re.I)
    for pattern in (
        # Prices and discounts
        r"优惠|優惠|折扣码|满减|(?<![\d.])\d(?:\.\d)?折|[一二三四五六七八九]折|立减|月费|月付|年付|套餐|包月|首充|首存|充值|特惠|大促|USDT|支付宝"
        r"|微信支付|低至|\d\s*(?:元|￥|R)\s*(?:/|起|\d)|￥\s*\d",
        # Calls to action
        r"(?:立即|即刻|点击|点我|免费|一键)\s*(?:免费)?(?:注册|加入|体验|购买|开玩|启动|领取|试用)|注册链接|邀请链接|官网|官方网址|客服|商务合作|频道专属"
        r"|店铺|进店|包邮|下单|进入游戏|开玩|点击进入|(?:下方|私密)(?:按钮|入口)|不如玩",
        # Sales talk
        r"(?:机场|梯子|VPN|加速器)\S{0,6}推荐|推荐\S{0,6}(?:机场|梯子)|稳定运营|长期稳定|性价比|无限流量|不限速|无限速|不限设备|多端同时|零门槛|零氪|无限制|售后|招代理|日赚|兼职|佣金|返佣|试用|解锁|TG\s*必备|属于自己的",
    )
)


def _body(text: str) -> str:
    """Drop the signature: whatever follows a ruled line, and a closing row of links."""

    parts = _SEPARATOR_RE.split(text, maxsplit=1)
    head = parts[0]
    if len(parts) > 1 and sum(char.isalnum() for char in head) >= 4:
        return head
    lines = [line for line in text.split("\n") if line.strip()]
    return "\n".join(lines[:-1]) if len(lines) > 4 else text


def is_advertisement(text: str) -> bool:
    if not text:
        return False
    opening = re.sub(r"[*_`~\[\]]+", "", text[:400]).lstrip()[:160]
    label = _LABEL_RE.search(opening)
    if label and label.start() < 40:
        return True
    if opening.startswith("#") and not _SUBJECT_TAG_RE.match(opening):
        # Archive posts open with their own content tags; sponsor lines come after them.
        return False
    pitches = [found.start() for subject in _SUBJECTS if (found := subject.search(opening))]
    if not pitches:
        return False
    body = _body(text)
    if not any(subject.search(body[:400]) for subject in _SUBJECTS):
        return False
    points = sum(1 for cue in _CUES if cue.search(body))
    # A referral link settles it when the post starts with the pitch instead of a title of its own.
    points += (2 if min(pitches) < 30 else 1) * bool(_REFERRAL_RE.search(body))
    points += sum(1 for subject in _SUBJECTS if subject.search(body)) - 1
    return points >= 2
