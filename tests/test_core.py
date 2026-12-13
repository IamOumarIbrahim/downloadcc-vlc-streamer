import os
import tempfile
import threading
import unittest

import downloadcc
import search_engine


class TestTitleMatching(unittest.TestCase):
    def test_exact_and_tagged_titles(self):
        self.assertTrue(search_engine.is_correct_title("Bones.and.All.2022.1080p.WEBRip.x264-YTS", "Bones and All"))
        self.assertTrue(search_engine.is_correct_title("[Group] Mr.Robot.S01E01.720p.x264", "Mr. Robot"))
        self.assertTrue(search_engine.is_correct_title("Office.S02E05.720p", "The Office (US)"))

    def test_rejects_false_positives(self):
        self.assertFalse(search_engine.is_correct_title("Bones.and.All.Behind.The.Scenes.2022", "Bones and All"))
        self.assertFalse(search_engine.is_correct_title("Inception.2.Fake.2025", "Inception"))


class TestStagingAndPostProcessing(unittest.TestCase):
    def test_get_staging_dir_uses_hash_prefix(self):
        path = downloadcc.get_staging_dir("/tmp/out", "BFE546BFA8AC320C4EF2754CE3CA72D6AF57E5D2", "123")
        self.assertEqual(path, "/tmp/out/staging_bfe546bfa8ac")

    def test_post_process_tv_renames_and_skips_sample(self):
        with tempfile.TemporaryDirectory() as tmp:
            staging = os.path.join(tmp, "staging")
            dest = os.path.join(tmp, "dest")
            os.makedirs(os.path.join(staging, "Sample"), exist_ok=True)

            ep_file = os.path.join(staging, "Mr.Robot.S01E02.720p.mp4")
            sample_file = os.path.join(staging, "Sample", "Mr.Robot.S01E02.sample.mp4")
            with open(ep_file, "wb") as f:
                f.write(b"real_episode_data")
            with open(sample_file, "wb") as f:
                f.write(b"tiny_sample")

            ok = downloadcc.post_process_files(staging, dest, is_movie=False)
            self.assertTrue(ok)
            expected = os.path.join(dest, "Season 01", "S_01_E_02.mp4")
            self.assertTrue(os.path.exists(expected))
            with open(expected, "rb") as f:
                self.assertEqual(f.read(), b"real_episode_data")

    def test_post_process_movie_keeps_filename(self):
        with tempfile.TemporaryDirectory() as tmp:
            staging = os.path.join(tmp, "staging")
            dest = os.path.join(tmp, "dest")
            os.makedirs(staging, exist_ok=True)
            movie_file = os.path.join(staging, "Bones.and.All.2022.mp4")
            with open(movie_file, "wb") as f:
                f.write(b"movie_bytes")

            ok = downloadcc.post_process_files(staging, dest, is_movie=True)
            self.assertTrue(ok)
            self.assertTrue(os.path.exists(os.path.join(dest, "Bones.and.All.2022.mp4")))


class TestQueueThreadSafety(unittest.TestCase):
    def test_concurrent_save_and_load_queue(self):
        orig_dir = downloadcc.QUEUE_DIR
        orig_path = downloadcc.QUEUE_PATH
        try:
            with tempfile.TemporaryDirectory() as tmp:
                downloadcc.QUEUE_DIR = tmp
                downloadcc.QUEUE_PATH = os.path.join(tmp, "queue.json")
                errors = []

                def writer(idx):
                    try:
                        for n in range(10):
                            downloadcc.save_queue({"queue": [{"id": f"{idx}-{n}"}]})
                            data = downloadcc.load_queue()
                            self.assertIn("queue", data)
                    except Exception as e:
                        errors.append(e)

                threads = [threading.Thread(target=writer, args=(i,)) for i in range(4)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
                self.assertEqual(errors, [])
        finally:
            downloadcc.QUEUE_DIR = orig_dir
            downloadcc.QUEUE_PATH = orig_path


class TestV4SpeedFeatures(unittest.TestCase):
    def test_get_best_trackers_prioritizes_swarm_trackers(self):
        extra = ["udp://swarm-specific.example:6969/announce"]
        merged = downloadcc.get_best_trackers(extra_trackers=extra)
        self.assertEqual(merged[0], extra[0])
        self.assertLessEqual(len(merged), 30)

    def test_dht_state_save_and_restore(self):
        orig_path = downloadcc.DHT_STATE_PATH
        try:
            with tempfile.TemporaryDirectory() as tmp:
                downloadcc.DHT_STATE_PATH = os.path.join(tmp, "dht_state.bin")
                ses = downloadcc.get_shared_session()
                self.assertIsNotNone(ses)
                downloadcc.save_session_state()
                self.assertTrue(os.path.isfile(downloadcc.DHT_STATE_PATH))
                self.assertGreater(os.path.getsize(downloadcc.DHT_STATE_PATH), 50)
        finally:
            downloadcc.DHT_STATE_PATH = orig_path

    def test_download_with_failover_advances_to_backup(self):
        tried = []
        orig_dl = downloadcc.download_torrent
        orig_pp = downloadcc.post_process_files
        try:
            def fake_dl(ih, name, dest_dir, staging_dir, **kwargs):
                tried.append((ih, kwargs.get("has_backups")))
                return ih == "B" * 40

            downloadcc.download_torrent = fake_dl
            downloadcc.post_process_files = lambda *a, **kw: True

            cands = [
                {"info_hash": "A" * 40, "name": "Dead Swarm"},
                {"info_hash": "B" * 40, "name": "Healthy Backup"},
            ]
            ok = downloadcc.download_with_failover(cands, "/tmp", "/tmp/dest", is_movie=True)
            self.assertTrue(ok)
            self.assertEqual(tried, [("A" * 40, True), ("B" * 40, False)])
        finally:
            downloadcc.download_torrent = orig_dl
            downloadcc.post_process_files = orig_pp


if __name__ == "__main__":
    unittest.main()
