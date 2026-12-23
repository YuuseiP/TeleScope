from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from telescope_core import storage as storage_module
from telescope_core.ads import is_advertisement
from telescope_core.models import SearchIn
from telescope_core.storage import ReadOnlyStorage, Storage

CHANNEL = {"id": 7, "title": "Fixture", "username": "fixture", "kind": "channel"}
VPN_AD = (
    "**[示例云 | 全球化网络加速服务](https://vpn.invalid/#/register&code=abc123)**\n"
    "最高可达 2000Mbps+ 带宽\n频道专属九折优惠码：good\n9元138g 17.82元288g"
)
SIGNED_POST = (
    "#ASMR #Fixture 雨夜的掏耳\n________________________________\n本字幕只供学习交流使用\n"
    "________________________________\n[机场VPN加速器推荐](https://vpn.invalid/)\n超高性价比 [点击免费注册](https://vpn.invalid/register)"
)


def message(telegram_id: int, text: str) -> dict[str, object]:
    return {"telegram_id": telegram_id, "sent_at": f"2026-12-{telegram_id:02d}T00:00:00+00:00", "text": text, "media_type": "text"}


class AdvertisementRuleTests(unittest.TestCase):
    def test_posts_whose_body_is_a_pitch_are_recognized(self) -> None:
        for text in (
            VPN_AD,
            "#广告 任何内容",
            # Starts with the pitch and links somebody's referral code, without any stock sales phrase.
            "**✨**[DZMM— 今天想怎么玩？](https://t.me/fixturebot/app?startapp=f_12)\n24小时随时待命，只为你一人服务",
            "**#AD** 新角色登场",
            "#互推\n【分享】[某频道](https://t.me/fixture)",
            "[【奈奈的酒馆AI】](https://t.me/fixturebot/app?startapp=f_1234)\n每日登录领免费积分\n立即体验",
            "机场梯子推荐：http://vpn.invalid 10元/300G 20元/600G",
            "TG必备的搜索引擎，极搜帮你精准找到想要的群组、频道，点击下方按钮进行搜索",
        ):
            with self.subTest(text=text[:20]):
                self.assertTrue(is_advertisement(text))

    def test_ordinary_posts_survive_sponsor_lines_and_lookalike_words(self) -> None:
        for text in (
            "",
            SIGNED_POST,
            "#Fixture [月付机场可以体验](https://vpn.invalid/#/register?code=abc)",
            "【简体中文版】一个标题足够长的示例作品，讲述发生在图书馆里的故事 #作者 #RJ00000000 [AI风月](https://ai.invalid/?ref_id=c7) [频道](https://t.me/a)",
            "名称：示例冒险\n版本：v1.0\n标签：#RPG\n容量：2G\n简介：很好玩\n[资源搜索](https://t.me/a) [机场推荐](https://t.me/b)",
            # Cutting the opening short must not turn "#ADV" into "#AD".
            "游戏：很长很长的示例标题用来凑够长度的文字啊啊啊 平台：#PC 类型：#ADV 简介",
            "机场见闻：今天在机场等飞机",
            "这款游戏的官网打七折，解锁全部关卡",
        ):
            with self.subTest(text=text[:20]):
                self.assertFalse(is_advertisement(text))


class AdvertisementIndexTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.store = Storage(self.root)
        self.store.upsert_messages(CHANNEL, [message(1, SIGNED_POST), message(2, VPN_AD)])

    def visible(self, store: Storage, **query: object) -> set[int]:
        return {item["telegram_id"] for item in store.search(SearchIn(**query))["items"]}

    def test_search_hides_recognized_ads_and_can_still_show_them(self) -> None:
        result = self.store.search(SearchIn())
        self.assertEqual((result["total"], result["hidden_ad_count"]), (1, 1))
        self.assertEqual(self.visible(self.store), {1})
        self.assertEqual(self.visible(self.store, include_hidden_ads=True), {1, 2})
        self.assertEqual(self.visible(self.store, query="加速"), {1})
        # An edited post is judged again.
        self.store.upsert_messages(CHANNEL, [message(2, "改成了普通内容")])
        self.assertEqual(self.visible(self.store), {1, 2})

    def test_existing_archives_are_rechecked_once_per_rule_version(self) -> None:
        with self.store.transaction() as db:
            db.execute("DELETE FROM message_ads")
        self.assertEqual(self.visible(self.store), {1, 2})
        self.assertEqual(self.store.refresh_ad_index(), 1)
        self.assertEqual(self.visible(self.store), {1})
        self.assertIsNone(self.store.refresh_ad_index())
        with patch.object(storage_module, "AD_RULES_VERSION", 10_000), \
                patch.object(storage_module, "is_advertisement", return_value=False):
            self.assertEqual(self.store.refresh_ad_index(), 0)
        self.assertEqual(self.visible(self.store), {1, 2})

    def test_archives_without_the_index_stay_readable_and_are_upgraded(self) -> None:
        with self.store.transaction() as db:
            db.execute("DROP TABLE message_ads")
            db.execute("DROP TABLE archive_meta")
        self.assertEqual(self.visible(ReadOnlyStorage(self.root)), {1, 2})
        upgraded = Storage(self.root)
        self.assertEqual(upgraded.refresh_ad_index(), 1)
        self.assertEqual(self.visible(ReadOnlyStorage(self.root)), {1})


class ArchiveStartupTests(unittest.TestCase):
    def test_missing_full_text_rows_are_noticed_and_rebuilt(self) -> None:
        with TemporaryDirectory() as tmp:
            store = Storage(tmp)
            store.upsert_messages(CHANNEL, [message(1, "needle in the archive")])
            with store.transaction() as db:
                self.assertTrue(store._search_index_is_complete(db))
                db.execute("INSERT INTO message_search(message_search) VALUES('delete-all')")
                # Counting the external-content table itself cannot see the damage.
                self.assertEqual(db.execute("SELECT COUNT(*) FROM message_search").fetchone()[0], 1)
                self.assertFalse(store._search_index_is_complete(db))
            reopened = Storage(tmp)
            with reopened.read_transaction() as db:
                hits = db.execute("SELECT COUNT(*) FROM message_search WHERE message_search MATCH 'needle'").fetchone()[0]
            self.assertEqual(hits, 1)

    def test_numbering_and_random_codes_stay_out_of_the_tag_dictionary(self) -> None:
        with TemporaryDirectory() as tmp:
            store = Storage(tmp)
            store.upsert_messages(CHANNEL, [message(1, "#01 #000000- #_ #_072q #r18 #3dio #舔耳 #_私藏")])
            for source in (store, ReadOnlyStorage(tmp)):
                self.assertEqual(set(source.tag_dictionary()["tags"]), {"#r18", "#3dio", "#舔耳", "#_私藏"})
            # Only the dictionary drops them: the message keeps its tags and can be found by them.
            item = store.search(SearchIn(query="#01"))["items"][0]
            self.assertIn("#_072q", item["tags"])


if __name__ == "__main__":
    unittest.main()
