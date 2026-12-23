"""Message reactions: storing, refreshing, sorting and stepping aside for message syncs."""

from __future__ import annotations

import asyncio
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from telescope_core.models import SearchIn
from telescope_core.services import TeleScopeService
from telescope_core.storage import ReadOnlyStorage, Storage, reaction_counts

CHANNEL = {"id": 1, "title": "Reactions", "username": None, "kind": "channel"}


def message(number: int, reactions: Any = None, **extra: Any) -> dict[str, Any]:
    row = {
        "telegram_id": number, "sent_at": f"2026-01-{number:02d}T00:00:00+00:00", "media_type": "text",
        "text": f"message number {number}", **extra,
    }
    return row if reactions is None else {**row, "reactions": reactions}


def telegram_reactions(*pairs: tuple[Any, int]) -> SimpleNamespace:
    results = [
        SimpleNamespace(count=count, reaction=SimpleNamespace(emoticon=key) if isinstance(key, str) else SimpleNamespace(document_id=key))
        for key, count in pairs
    ]
    return SimpleNamespace(results=results)


class ReactionGateway:
    """Fake Telegram: scripted reaction counts, no network."""

    def __init__(self, reactions: dict[int, Any]) -> None:
        self.reactions = reactions
        self.batches: list[list[int]] = []
        self.history = list(range(12, 0, -1))
        self.on_batch: Any = None
        self.new_messages: list[dict[str, Any]] = []

    async def fetch_reactions(self, dialog: dict[str, Any], before: int, limit: int) -> list[tuple[int, Any]]:
        page = [number for number in self.history if number < before][:limit]
        self.batches.append(page)
        if self.on_batch:
            await self.on_batch()
        return [(number, self.reactions.get(number, [])) for number in page]

    async def iter_messages(self, dialog: Any, limit: int | None = None, min_id: int = 0, max_id: int = 0):
        for item in self.new_messages:
            if item["telegram_id"] > min_id:
                yield dict(item)


class ReactionStorageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.directory.cleanup)
        self.store = Storage(self.directory.name)
        self.store.initialize()

    def order(self, **options: Any) -> list[int]:
        return [item["telegram_id"] for item in self.store.search(SearchIn(sort_order="reactions", **options))["items"]]

    def test_telegram_reactions_become_plain_counts(self) -> None:
        value = telegram_reactions(("❤\ufe0f", 3), ("❤", 2), ("🤡", 9), (777, 1), ("💩", 0))
        self.assertEqual(reaction_counts(value), [("🤡", 9), ("❤", 5), ("custom", 1)])
        self.assertEqual(reaction_counts(None), [])

    def test_search_ranks_by_total_or_by_one_emoji_and_pages_without_gaps(self) -> None:
        self.store.upsert_messages(CHANNEL, [
            message(1, [["❤", 2]]), message(2), message(3, [["🤡", 5], ["❤", 1]]), message(4), message(5, [["❤", 4]]),
        ])
        self.assertEqual(self.order(), [3, 5, 1, 4, 2])
        self.assertEqual(self.order(reaction="❤\ufe0f"), [5, 1, 3, 4, 2])
        self.assertEqual(self.order(reaction="🤡"), [3, 5, 4, 2, 1])
        paged = [number for offset in range(6) for number in self.order(limit=1, offset=offset)]
        self.assertEqual(paged, [3, 5, 1, 4, 2])
        self.assertEqual([self.order(limit=2, offset=offset) for offset in (0, 2, 4)], [[3, 5], [1, 4], [2]])
        item = self.store.search(SearchIn(sort_order="reactions", limit=1))["items"][0]
        self.assertEqual(item["reactions"], [["🤡", 5], ["❤", 1]])

    def test_album_reactions_count_for_the_item_shown_in_search(self) -> None:
        # Newest first, as Telegram delivers them; the caption is on the last item, the reactions on the first.
        self.store.upsert_messages(CHANNEL, [
            message(6, [["❤", 1]]), message(5, grouped_id=77, media_type="image"),
            message(4, grouped_id=77, media_type="image", text=""), message(3, [["❤", 9]], grouped_id=77, media_type="image", text=""),
            message(2, [["❤", 5]]), message(1),
        ])
        self.assertEqual(self.order(), [5, 2, 6, 1])
        self.assertEqual([self.order(limit=1, offset=offset) for offset in range(5)], [[5], [2], [6], [1], []])
        self.assertEqual(self.store.search(SearchIn(query="number 5"))["items"][0]["reactions"], [["❤", 9]])

    def test_reactions_are_replaced_removed_and_listed(self) -> None:
        self.store.upsert_messages(CHANNEL, [message(1, [["❤", 2]]), message(2)])
        # An ordinary re-import that carries no reaction data keeps the stored counts.
        self.store.upsert_messages(CHANNEL, [message(1)])
        self.assertEqual(self.store.reaction_kinds()["items"], [{"emoji": "❤", "messages": 1, "total": 2}])
        self.assertEqual(self.store.save_reactions(1, {1: [], 2: [["🔥", 7]], 99: [["🔥", 1]]}), 1)
        self.assertEqual(self.store.reaction_kinds()["items"], [{"emoji": "🔥", "messages": 1, "total": 7}])
        self.store.delete_channel(1)
        self.assertEqual(self.store.reaction_kinds()["items"], [])

    def test_archive_without_the_reaction_table_still_opens_read_only(self) -> None:
        self.store.upsert_messages(CHANNEL, [message(1), message(2)])
        database = next(Path(self.directory.name).rglob("telescope.db"))
        with sqlite3.connect(database) as db:
            db.execute("DROP TABLE message_reactions")
        db.close()
        reader = ReadOnlyStorage(self.directory.name)
        reader.initialize()
        self.assertEqual([item["telegram_id"] for item in reader.search(SearchIn(sort_order="reactions"))["items"]], [2, 1])
        self.assertEqual(reader.reaction_kinds(), {"items": []})


    def test_cached_counts_survive_reaction_writes_but_not_message_writes(self) -> None:
        self.store.upsert_messages(CHANNEL, [message(1), message(2)])
        counted: list[int] = []
        original = self.store._search_counts

        def count(*args: Any, **kwargs: Any) -> tuple[int, int]:
            before = len(self.store._count_cache)
            result = original(*args, **kwargs)
            counted.append(len(self.store._count_cache) - before)
            return result

        self.store._search_counts = count
        self.assertEqual(self.store.search(SearchIn())["total"], 2)
        self.store.save_reactions(1, {1: [["❤", 1]]})
        self.assertEqual(self.store.search(SearchIn(sort_order="reactions"))["total"], 2)
        # Another process writes the same archive.
        Storage(self.directory.name).upsert_messages(CHANNEL, [message(3)])
        self.assertEqual(self.store.search(SearchIn())["total"], 3)
        self.assertEqual(counted, [1, 0, 1])


class ReactionRefreshTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.directory.cleanup)
        self.store = Storage(self.directory.name)
        self.store.initialize()
        self.store.upsert_messages(CHANNEL, [message(number) for number in range(1, 8)])
        self.gateway = ReactionGateway({number: [["❤", number]] for number in range(1, 8)})
        self.service = TeleScopeService(self.store, self.gateway)
        self.service.REACTION_BATCH_SIZE = 3
        self.service.REACTION_BATCH_PAUSE = 0
        self.addAsyncCleanup(self.service.stop)

    async def finished(self, job_id: str) -> dict[str, Any]:
        for _ in range(500):
            job = await self.service.sync_status(job_id)
            if job["state"] in {"completed", "failed"}:
                return job
            await asyncio.sleep(0.01)
        self.fail("the job did not finish")

    async def test_full_refresh_reads_every_message_once(self) -> None:
        job = await self.finished((await self.service.create_reaction_refresh())["job_id"])
        self.assertEqual((job["state"], job["messages_processed"], job["results"][0]["reacted"]), ("completed", 7, 7))
        self.assertEqual(self.gateway.batches, [[7, 6, 5], [4, 3, 2], [1], []])
        self.assertEqual(self.store.reaction_kinds()["items"], [{"emoji": "❤", "messages": 7, "total": 28}])

    async def test_small_sources_are_refreshed_first(self) -> None:
        self.store.upsert_messages({"id": 2, "title": "Zebra", "username": None, "kind": "channel"}, [message(1)])
        job = await self.finished((await self.service.create_reaction_refresh())["job_id"])
        self.assertEqual([item["channel_id"] for item in job["results"]], [2, 1])

    async def test_refresh_steps_aside_for_a_message_sync_and_resumes(self) -> None:
        self.gateway.new_messages = [message(8)]
        order: list[str] = []

        async def queue_sync() -> None:
            self.gateway.on_batch = None
            self.sync = await self.service.create_sync(self.incremental)

        from telescope_core.models import SyncIn
        self.incremental = SyncIn(channel_ids=[1], limit_per_channel=10, mode="incremental")
        self.gateway.on_batch = queue_sync
        original = self.gateway.iter_messages

        def iterate(*args: Any, **kwargs: Any):
            order.append(f"sync after {len(self.gateway.batches)} batch")
            return original(*args, **kwargs)

        self.gateway.iter_messages = iterate
        job = await self.finished((await self.service.create_reaction_refresh())["job_id"])
        self.assertEqual(order, ["sync after 1 batch"])
        self.assertEqual((job["state"], job["messages_processed"]), ("completed", 7))
        self.assertEqual(self.gateway.batches[:3], [[7, 6, 5], [4, 3, 2], [1]])

    async def test_incremental_sync_revisits_recent_messages(self) -> None:
        from telescope_core.models import SyncIn
        self.service.RECENT_REACTIONS = 2
        self.gateway.new_messages = [message(8)]
        await self.finished((await self.service.create_sync(SyncIn(channel_ids=[1], limit_per_channel=10, mode="incremental")))["job_id"])
        follow_up = next(job for job in self.store.list_sync_jobs() if job.mode == "reactions")
        await self.finished(follow_up.job_id)
        self.assertEqual(self.gateway.batches, [[8, 7]])


if __name__ == "__main__":
    unittest.main()
