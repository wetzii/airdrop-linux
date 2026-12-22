"""Der Dienst direkt, ohne Terminal und Fenster. Nummern: Befunde aus Issue #1."""
import asyncio, os, time, unittest
from unittest import mock
from base import Base
from airdrop import core, service


class Case(Base):
    async def asyncSetUp(self):
        self.s = service.Service(asyncio.get_running_loop())
        self.human = mock.Mock(**{"is_closing.return_value": True})
        self.s.clients[self.human] = service.HELLO  # jemand, der fragen kann
        self.task = asyncio.ensure_future(self.s.run())

    async def asyncTearDown(self):
        self.task.cancel()
        await self.s.shutdown()
        self.assertEqual(self.logged().count("start radio"), self.logged().count("stop radio") + self.dead)

    dead = 0  # Funk-Prozesse, die von selbst endeten

    async def until(self, cond, what="", seconds=8):
        end = time.monotonic() + seconds
        while not cond():
            self.assertLess(time.monotonic(), end, f"{what} kam nie: {self.s.state()}\n{self.logged()}")
            await asyncio.sleep(.02)

    async def asked(self):
        await self.until(lambda: self.s.requests, "Anfrage")
        return next(iter(self.s.requests))

    def names(self):
        return [r["name"] for r in self.s.recent][::-1]


class Receive(Case):
    async def both(self, fn):
        for old in ("", "1"):
            with self.subTest(old=old), mock.patch.dict(os.environ, FAKE_OLD=old):
                self.s.recent.clear(); await fn()
                self.s.receive(None, False, force=True)
                await self.until(lambda: self.s.radio_state == "off", "Funk aus")

    async def test_accept_one_message_for_all_files(self):
        async def go():
            open(f"{self.log}.notify", "w").close()
            self.s.receive(None, True)
            self.assertFalse(self.s.state()["receive"]["ready"])
            tid = await self.asked()
            t = self.s.state()["requests"][0]
            self.assertEqual((t["sender"], t["items"]), ("<b>Eve", ['a "1".jpg', "b.jpg"]))
            self.s.answer(tid, True)
            await self.until(lambda: len(self.s.recent) == 2, "Dateien")
            self.assertEqual(self.names(), ["a.jpg", "b.jpg"]); self.assertFalse(self.s.running)
            await asyncio.sleep(.2)
            self.assertEqual(self.notified().count("2 Dateien empfangen"), 1)
        await self.both(go)

    async def test_2_overlapping_transfers_both_end(self):
        self.env(FAKE="two")
        async def go():
            self.s.receive(None, True, minutes=.02)
            for _ in range(2): self.s.answer(await self.asked(), True)
            self.assertEqual(len(self.s.running), 2)
            await self.until(lambda: len(self.s.recent) == 2, "beide")
            self.assertEqual([(r["name"], r["sender"]) for r in self.s.recent][::-1], [("a.jpg", "Anna"), ("b.jpg", "Ben")])
            await self.until(lambda: not self.s.on, "Leerlauf-Ende")
        await self.both(go)

    async def test_2_and_6_accept_all(self):
        self.env(FAKE="two")
        async def go():
            seen = []
            with mock.patch.object(self.s, "start_transfer", side_effect=lambda t, f=self.s.start_transfer: (seen.append(t["items"]), f(t))):
                self.s.receive(None, True, minutes=.03, accept_all=True)
                await self.until(lambda: len(self.s.recent) == 2, "beide")
            self.assertEqual(seen, [["a.jpg"], ["b.jpg"]])
            await self.until(lambda: not self.s.on, "Leerlauf-Ende")
        await self.both(go)

    async def test_3_idle_end_waits_for_running_transfer(self):
        self.env(FAKE="slow", FAKE_TICKS="25")
        self.s.receive(None, True, minutes=.01)
        self.s.answer(await self.asked(), True)
        await self.until(lambda: self.s.running and next(iter(self.s.running.values()))["rate"] > 0, "Fortschritt")
        self.assertIsNone(self.s.state()["receive"]["until"])
        await self.until(lambda: len(self.s.recent) == 2, "Dateien")

    async def test_3_lost_transfer_does_not_keep_wifi_away(self):
        self.env(FAKE="lost")
        with mock.patch.object(service, "LOST", .5):
            self.s.receive(None, True, minutes=.01)
            self.s.answer(await self.asked(), True)
            await self.until(lambda: self.s.radio_state == "off", "Ende")

    async def test_4_bad_folder_never_touches_wifi(self):
        locked = self.tmp / "zu"; locked.mkdir(mode=0o500)
        for folder in (locked, locked / "neu", self.log):
            with self.assertRaises(service.Refused): self.s.receive(None, True, folder=str(folder))
        self.assertFalse(self.s.on); self.assertNotIn("start radio", self.logged())

    async def test_4_folder_gone_while_radio_starts(self):
        self.env(FAKE="slowradio")
        self.s.receive(None, True); self.s.folder = str(self.log)
        await self.until(lambda: self.s.radio_state == "off", "Funk aus")
        self.assertIn("Zielordner", self.s.note["text"]); self.assertFalse(self.s.on)

    async def test_7_folder_change(self):
        self.env(FAKE="lost")
        new = self.tmp / "neu"
        self.s.receive(None, True); tid = await self.asked()
        with self.assertRaises(service.Refused): self.s.set_folder(str(new))
        self.s.answer(tid, True)
        with self.assertRaises(service.Refused): self.s.set_folder(str(new))
        self.s.running.clear(); self.s.set_folder(str(new))
        await self.until(lambda: f"--dir {new}" in self.logged(), "neuer Empfänger")
        self.assertLess(self.logged().index("stop receive"), self.logged().index(f"--dir {new}"))
        self.assertEqual(self.logged().count("start radio"), 1)

    async def test_10_ready_only_when_receiver_says_so(self):
        self.env(FAKE="slowstart")
        self.s.receive(None, True)
        await self.until(lambda: self.s.receiver, "Prozess")
        self.assertFalse(self.s.state()["receive"]["ready"])
        await self.until(lambda: self.s.state()["receive"]["ready"], "bereit")

    async def test_11_closing_window_finishes_transfer_first(self):
        self.env(FAKE="slow")
        self.s.receive("fenster", True, hold=True)
        self.s.answer(await self.asked(), True)
        self.s.left("fenster")
        self.assertTrue(self.s.on and self.s.draining)
        await self.until(lambda: self.s.radio_state == "off", "Ende")
        self.assertEqual(len(self.s.recent), 2)

    async def test_switched_on_elsewhere_survives_closed_window(self):
        self.env(FAKE="quiet")
        self.s.receive("fenster", True, hold=True); self.s.receive("leiste", True)
        self.s.left("fenster"); self.assertTrue(self.s.on)
        self.s.receive("leiste", False); self.assertFalse(self.s.on)

    async def test_12_names_are_harmless(self):
        self.env(FAKE="spoof")
        async def go():
            self.s.receive(None, True); await self.asked()
            t = self.s.state()["requests"][0]
            self.assertNotIn("\n", t["sender"]); self.assertLessEqual(len(t["sender"]), 60)
            self.assertEqual(t["items"], ["agpj.exe"])
        await self.both(go)

    async def test_withdrawn_is_never_answered(self):
        self.env(FAKE="withdraw")
        async def go():
            self.log.write_text("")
            self.s.receive(None, True); tid = await self.asked()
            await self.until(lambda: not self.s.requests, "Rückzug")
            with self.assertRaises(service.Refused): self.s.answer(tid, True)
            self.assertNotIn("answer", self.logged())
        await self.both(go)

    async def test_late_yes_never_reaches_owly(self):
        self.env(FAKE_OLD="1")
        self.s.receive(None, True); tid = await self.asked()
        self.s.receiver.asked -= core.ANSWER_SECONDS + 1
        with self.assertRaises(service.Refused): self.s.answer(tid, True)
        await asyncio.sleep(.2); self.assertNotIn("answer", self.logged())

    async def test_unanswered_request_expires(self):
        with mock.patch.object(core, "ANSWER_SECONDS", .5):
            self.s.receive(None, True); await self.asked()
            await self.until(lambda: not self.s.requests, "Ablauf")
        self.assertNotIn("answer", self.logged())

    async def test_nobody_there_to_ask_opens_app(self):
        self.s.clients[self.human] = service.HELLO | {"asks": False}
        self.env(WAYLAND_DISPLAY="x")
        with mock.patch.object(service, "spawn") as spawn:
            self.s.receive(None, True); await self.asked()
        spawn.assert_called_once_with("gui")

    async def test_nobody_there_and_no_screen_declines(self):
        self.s.clients.clear(); self.s.receive(None, True)
        await self.until(lambda: '"accept": false' in self.logged(), "Absage")
        self.assertIn("Abgelehnt", self.s.note["text"]); self.assertFalse(self.s.requests)

    async def test_watching_does_not_keep_service_alive(self):
        for passive in (True, False):
            self.s.clients[self.human] = service.HELLO | {"passive": passive}
            s = self.s; s.free_since = time.monotonic()
            with mock.patch.object(service, "LINGER", .1), self.subTest(passive=passive):
                done, _ = await asyncio.wait([t := asyncio.ensure_future(s.run())], timeout=2.6)
                self.assertEqual(bool(done), passive); t.cancel()

    async def test_state_comes_before_reply(self):
        self.env(FAKE="quiet")
        path = str(self.tmp / "s"); server = await asyncio.start_unix_server(self.s.serve, path)
        r, w = await asyncio.open_unix_connection(path)
        w.write(b'{"cmd": "receive", "on": true, "hold": true, "seq": 7}\n')
        lines = [core.parse(await r.readline()) for _ in range(3)]
        self.assertTrue(lines[1]["state"]["receive"]["on"]); self.assertEqual(lines[2], {"reply": 7, "error": ""})
        w.close(); await self.until(lambda: not self.s.on, "Ende mit der Verbindung"); server.close()

    async def test_failed(self):
        self.env(FAKE="fails")
        async def go():
            self.s.receive(None, True); self.s.answer(await self.asked(), True)
            await self.until(lambda: not self.s.running, "Fehler")
            self.assertIn("phone left", self.s.note["text"])
        await self.both(go)

    async def test_14_off_while_starting_waits_for_radio(self):
        self.env(FAKE="slowradio")
        self.s.receive(None, True); await asyncio.sleep(.25)
        self.s.receive(None, False); await asyncio.sleep(.1)
        self.assertNotIn("stop radio", self.logged())  # owly könnte das WLAN noch nicht zurückgeben
        await self.until(lambda: self.s.radio_state == "off", "Funk aus")
        self.assertIn("stop radio", self.logged())

    async def test_off_and_on_again(self):
        self.env(FAKE="quiet")
        self.s.receive(None, True); await self.until(lambda: self.s.ready, "bereit")
        self.s.receive(None, False); self.s.receive(None, True)
        await self.until(lambda: self.s.ready and self.logged().count("start receive") == 2, "wieder bereit")

    async def test_radio_timeout_says_so(self):
        self.env(FAKE="slowradio")
        with mock.patch.object(core, "RADIO_TIMEOUT", .3):
            self.s.receive(None, True)
            await self.until(lambda: self.s.radio_state == "off", "Funk aus")
        self.assertIn("nicht hoch", self.s.note["text"]); self.assertFalse(self.s.on)


class NoCard(Case):
    dead = 1

    async def test_radio_failure(self):
        self.env(FAKE="nocard")
        self.s.receive(None, True)
        await self.until(lambda: not self.s.on, "aus")
        self.assertIn("no usable card", self.s.note["text"])

    async def test_9_radio_dies_while_sending(self):
        self.env(FAKE="radiodies")
        self.s.send(None, [str(self.log)], to="abc")
        await self.until(lambda: self.s.out["phase"] == "failed", "Fehler")
        reason = self.s.out["reason"]; self.assertIn("went down", reason)
        await self.until(lambda: "stop send" in self.logged(), "Sender beendet")
        await asyncio.sleep(.3)
        self.assertEqual((self.s.out["phase"], self.s.out["reason"]), ("failed", reason))


class Send(Case):
    async def go(self, **kw):
        self.s.send("fenster", [str(self.log)], **kw)
        await self.until(lambda: self.s.out["devices"] or self.s.out["phase"] == "failed", "Gerät")

    async def test_send(self):
        for old in ("", "1"):
            with self.subTest(old=old), mock.patch.dict(os.environ, FAKE_OLD=old):
                await self.go(); self.assertEqual(self.s.out["devices"], [{"id": "abc", "name": 'Annas "iPhone"'}])
                self.s.pick("abc")
                await self.until(lambda: self.s.out["phase"] == "done", "gesendet")
                self.assertIn(f"send --to abc -- {self.log}", self.logged())
                await self.until(lambda: self.s.radio_state == "off", "WLAN zurück")

    async def test_declined(self):
        self.env(FAKE="decline")
        await self.go(); self.s.pick("abc")
        await self.until(lambda: self.s.out["phase"] == "failed", "abgelehnt")
        self.assertIn("abgelehnt", self.s.out["reason"])

    async def test_5_second_send_is_refused_not_mixed(self):
        self.env(FAKE="slowsend")
        await self.go(); self.s.pick("abc")
        await self.until(lambda: self.s.out["bytes"] and self.s.out["rate"], "Fortschritt")
        with self.assertRaises(service.Refused): self.s.send("anderes", [str(self.log)])
        self.s.left("anderes"); self.assertEqual(self.s.radio_state, "on")

    async def test_8_browse_error_is_shown(self):
        self.env(FAKE="browsefails")
        await self.go(); self.assertIn("no such device", self.s.out["reason"])

    async def test_nobody_found_gives_wifi_back_and_can_retry(self):
        self.env(FAKE="nobody")
        await self.go(); self.assertIn("Bluetooth", self.s.out["reason"])
        await self.until(lambda: self.s.radio_state == "off", "WLAN zurück")
        self.env(FAKE=""); self.s.search()
        await self.until(lambda: self.s.out["devices"], "Gerät")

    async def test_no_choice_gives_wifi_back(self):
        with mock.patch.object(service, "CHOOSE", .3):
            await self.go(); await self.until(lambda: self.s.radio_state == "off", "WLAN zurück")

    async def test_closed_window_cancels_search_but_receiving_goes_on(self):
        self.env(FAKE="quiet"); self.s.receive(None, True)
        await self.go(); self.s.left("fenster")
        self.assertIsNone(self.s.out); await asyncio.sleep(.2); self.assertEqual(self.s.radio_state, "on")

    async def test_bad_files(self):
        for files in ([], [str(self.tmp)], ["/gibt/es/nicht"]):
            with self.assertRaises(service.Refused): self.s.send(None, files)
        self.assertNotIn("start radio", self.logged())


class Risk(Base):
    def check(self, driver, release):
        with mock.patch.dict(os.environ, AIRDROP_FORCE=""), \
             mock.patch("glob.glob", return_value=[f"/x/{driver}"]), \
             mock.patch("os.uname", return_value=mock.Mock(release=release)):
            return bool(core.risk())

    def test_only_intel_on_7(self):
        self.assertTrue(self.check("iwlwifi", "7.2.14-arch1-1"))
        self.assertFalse(self.check("iwlwifi", "6.18.60-1-lts"))
        self.assertFalse(self.check("mt7925e", "7.2.14-arch1-1"))


if __name__ == "__main__":
    unittest.main()
