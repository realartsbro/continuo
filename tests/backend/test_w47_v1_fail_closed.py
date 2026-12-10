"""Lane w47-v1: the take line's round-9 findings (cold review r9: H14, H15, H16).

H14: the tombstone pass never cancels on an unreadable ledger; only a definite "no such row" counts as "nothing owns
this prompt". The reviewer's probe cr6/test_unreadable_ledger.py is rewritten here to the correct outcome.
H15: a low-rate watcher looks while live tombstones exist (a sender killed right after its POST, no later request).
H16: a cancel that got no answer may or may not have been kept (no receipt -> no promise): check the take, Stop again (r10 B4-2).
Real temp ledger and line store, fake engine only (nothing reaches ComfyUI). Child processes are this test's own.
"""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from unittest import mock

sys.path.insert(0, os.getcwd())
from tests.backend.test_w47_u1_engine_truth import FileEngine, _U1, _child_fixture  # noqa: E402

FAST = .1  # the watcher's interval in these tests (15 s in the product)


class _V1(_U1):
    def tomb_live(self, crid):
        tomb = self.tomb(crid)
        return tomb is not None and tomb.get('stopped_at') is None

    def cancels(self):
        return [c for c in self.fake_client.calls if c[0] == 'cancel_prompt']

    def sending(self, prefix):
        """A take handed to ComfyUI whose answer was lost: its ledger row is sending (queued, no prompt id)."""
        job = self.second_on_the_line(prefix)
        self.fake_client.submit_error = ConnectionResetError('lost answer')
        try:
            self.step()
        finally:
            self.fake_client.submit_error = None
        self.assertEqual(self.ledger_state(job), ('queued', None))
        return job, self.ledger(job).client_request_id

    def fast_watcher(self):
        return mock.patch.multiple(self.api, create=True, _VQ_TOMB_WATCH_SECONDS=FAST, _VQ_TOMB_LOOK_SECONDS=.05)

    def watcher(self):
        return getattr(self.api, '_vq_tomb_watcher', lambda: None)()

    def wait_for(self, check, seconds=20):
        deadline = time.monotonic() + seconds
        while not check() and time.monotonic() < deadline:
            time.sleep(.05)
        return check()


# --- H14: never cancel on an unreadable ledger ------------------------------------------------------------------------
class TestH14UnreadableLedger(_V1):
    def test_cr6_unreadable_ledger_corrected_the_bound_take_is_not_cancelled(self):
        """cr6/test_unreadable_ledger.py, same steps, correct outcome: a live take bound to its prompt and a coexisting
        tombstone; the ledger read fails transiently. Nothing is decided: no engine call, the take stays queued with its
        prompt, the tombstone stays live, no note. With the read working again the pass drops the tombstone."""
        job = self.submit('cr6-ledger-busy')['details']['id']
        record = self.ledger(job)
        self.assertTrue(record.provider_job_id and not record.is_terminal)
        self.api._vq_tomb_write(record.client_request_id, job)
        self.fake_client.queue_result['queue_pending'] = [[1, record.provider_job_id, {}, {'studio': {'client_request_id': record.client_request_id}}, []]]
        with mock.patch.object(self.api, '_read_ledger_row', side_effect=OSError('temporary ledger read failure')):
            asyncio.run(self.api._vq_tomb_pass(force=True))
        print('H14_UNREADABLE:', self.ledger_state(job), self.cancels(), self.tomb(record.client_request_id))
        self.assertNotIn(('cancel_prompt', record.provider_job_id), self.fake_client.calls)
        self.assertEqual(self.ledger_state(job), ('queued', record.provider_job_id))
        self.assertTrue(self.tomb_live(record.client_request_id), 'an unreadable ledger decided the tombstone')
        self.assertEqual(self.cause(job), '')
        asyncio.run(self.api._vq_tomb_pass(force=True))  # the read works again: the take's own prompt
        self.assertIsNone(self.tomb(record.client_request_id))
        self.assertEqual(self.cancels(), [])
        self.assertEqual(self.ledger_state(job), ('queued', record.provider_job_id))

    def test_only_a_definite_no_such_row_lets_the_pass_stop_a_found_prompt(self):
        job, crid = self.sending('v1nf')
        self.api._vq_tomb_write(crid, job)
        self.fake_client.queue_result['queue_pending'] = [[9, 'comfy-orphan', {}, {'studio': {'client_request_id': crid}}, []]]
        for error in (RuntimeError('ledger projection is unavailable'), PermissionError('locked')):
            with mock.patch.object(self.api, '_read_ledger_row', side_effect=error):
                asyncio.run(self.api._vq_tomb_pass(force=True))
            self.assertEqual(self.cancels(), [], error)
        with mock.patch.object(self.api, '_read_ledger_row', side_effect=self.api._comfy_job_store_module.JobNotFoundError()):
            asyncio.run(self.api._vq_tomb_pass(force=True))
        self.assertEqual(self.cancels(), [('cancel_prompt', 'comfy-orphan')])
        self.assertFalse(self.tomb_live(crid))

    def test_tombstone_then_killed_before_the_give_up_then_the_sender_binds_no_pass_and_no_restart_stops_it(self):
        """The reviewer's interleaving: the give-up wrote its tombstone and died before its compare-and-set; the sender
        then bound the very prompt. A pass with a transient read error, and a restarted process, never stop it."""
        job, crid = self.sending('v1il')
        self.api._vq_tomb_write(crid, job)  # the give-up's first step; it is killed before the ledger move
        barrier = Path(self.temp_dir.name) / 'v1il'
        barrier.mkdir()
        engine = FileEngine(barrier / 'engine.json')
        engine.install(self.fake_client)
        engine.write({'pending': [[1, 'comfy-bound', {}, {'studio': {'client_request_id': crid}}, []]], 'cancelled': [], 'n': 1})
        bound = asyncio.run(self.api._v4_bind_or_stop(self.ledger(job), None, 'comfy-bound', self.fake_client))
        self.assertEqual(bound.provider_job_id, 'comfy-bound')
        self.assertTrue(self.tomb_live(crid), 'the dead give-up left its tombstone')
        with mock.patch.object(self.api, '_read_ledger_row', side_effect=OSError('busy ledger')):
            asyncio.run(self.api._vq_tomb_pass(force=True))
        self.assertEqual(engine.read()['cancelled'], [])
        self.assertEqual(self.ledger_state(job), ('queued', 'comfy-bound'))
        child = subprocess.run([sys.executable, __file__, 'restart-step', str(barrier), str(self.api._vq_path()),
                                str(self.api._comfy_store().path)], capture_output=True, text=True, cwd=os.getcwd(), timeout=180)
        self.assertEqual(child.returncode, 0, child.stderr[-3000:])
        report = json.loads(child.stdout.strip().splitlines()[-1])
        print('H14_INTERLEAVING_RESTART:', report, engine.read())
        self.assertEqual(report['cancels'], [])
        self.assertEqual(engine.read()['cancelled'], [])
        self.assertEqual(self.ledger_state(job), ('queued', 'comfy-bound'))
        self.assertIsNone(self.tomb(crid), 'the restarted pass retires the tombstone of a bound take')

    def test_a_timed_out_submit_with_an_unreadable_ledger_never_says_it_was_not_sent(self):
        """The same pattern in the submit bound (_v4_submit_timed_out): an unreadable ledger was read as 'no row' and
        answered 'so it was not sent'. Unreadable is not missing: the answer claims nothing and decides nothing."""
        job, crid = self.sending('v1to')
        request = self.api.SubmitRequest(schema='studio.generation-request/1', provider_id='comfyui-local',
                                         target_id='minimax-h3-t2v', args={'prompt': 'x'}, client_request_id=crid)
        with mock.patch.object(self.api, '_read_client_row', side_effect=OSError('temporary ledger read failure')):
            answer = self.api._v4_submit_timed_out(request)
        self.assertNotIn('not sent', answer.get('reason_text', ''), answer)
        self.assertIn('could not read whether ComfyUI took it', answer.get('reason_text', ''), answer)
        self.assertEqual(self.ledger_state(job), ('queued', None))
        self.assertEqual(self.cancels(), [])


# --- H15 part 1: look while there is something to look for -----------------------------------------------------------
class TestH15Watcher(_V1):
    def test_a_sender_killed_after_its_post_with_no_later_request_the_watcher_alone_stops_the_copy(self):
        job = self.second_on_the_line('v1w')
        barrier = Path(self.temp_dir.name) / 'v1w'
        barrier.mkdir()
        engine = FileEngine(barrier / 'engine.json')
        engine.install(self.fake_client)
        with self.fast_watcher():
            child = subprocess.Popen([sys.executable, str(Path(__file__).with_name('test_w47_u1_engine_truth.py')),
                                      'kill-after-post', str(barrier), str(self.api._vq_path()), str(self.api._comfy_store().path)],
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=os.getcwd())
            try:
                self.assertTrue(self.wait_for(lambda: (barrier / 'at-seam').exists() or child.poll() is not None, 120))
                self.assertIsNone(child.poll(), (child.stderr.read() or '')[-3000:] if child.poll() is not None else '')
                self.poll_aged(job)  # the give-up (marker not listed yet): failed with its tombstone; the last request
                self.assertEqual(self.ledger_state(job), ('failed', None))
                (barrier / 'go').write_text('1', encoding='utf-8')
                self.assertTrue(self.wait_for(lambda: (barrier / 'posted').exists() or child.poll() is not None, 120))
                child.kill()  # hard kill right after its POST; no request, poll, list or start follows
                child.communicate(timeout=60)
            except BaseException:
                child.kill()
                child.communicate(timeout=60)
                raise
            late = json.loads((barrier / 'posted').read_text(encoding='utf-8'))
            stopped = self.wait_for(lambda: engine.read()['cancelled'] == [late], 30)
            print('H15_WATCHER_ALONE:', 'ledger=', self.ledger_state(job), 'engine=', engine.read())
            self.assertTrue(stopped, 'no actor looked for the late copy')
            self.assertEqual(engine.read()['pending'], [])
            # The watcher stops the copy on the engine first and notes the cause after it: wait for the note.
            self.assertTrue(self.wait_for(lambda: 'stopped' in self.cause(job), 10), self.cause(job))
            self.assertTrue(self.wait_for(lambda: self.watcher() is None, 10), 'the watcher ends with the last live tombstone')

    def test_never_more_than_one_watcher_per_process(self):
        with self.fast_watcher():
            job, crid = self.sending('v1e')
            self.api._vq_tomb_write(crid, job)
            first = self.watcher()
            self.assertIsNotNone(first, 'a live tombstone starts the watcher')
            for _ in range(3):
                self.api._vq_tomb_write(crid, job)
                self.api._vq_tomb_watch_start()
                self.api._vq_on_startup()
            self.assertIs(self.watcher(), first, 'never more than one watcher per process')
            self.assertEqual(sum(1 for t in __import__('threading').enumerate() if t.name == 'fs-video-tombs' and t.is_alive()), 1)
            time.sleep(4 * FAST)
            self.assertIs(self.watcher(), first, 'a tombstone of a take still sending stays looked for')
            self.assertEqual(self.cancels(), [], 'a take still sending is the lost-submit rule\'s, never stopped')

    def test_the_watcher_stops_a_given_up_copy_then_ends(self):
        with self.fast_watcher():
            job, crid = self.sending('v1s')
            self.assertTrue(self.api._v4_give_up_sending(self.ledger(job), 'submission_unknown', None).is_terminal)
            self.assertIsNotNone(self.watcher(), 'the give-up tombstone starts the watcher')
            self.fake_client.queue_result['queue_pending'] = [[9, 'comfy-late', {}, {'studio': {'client_request_id': crid}}, []]]
            self.assertTrue(self.wait_for(lambda: self.watcher() is None), 'the watcher did not end')
        self.assertIn(('cancel_prompt', 'comfy-late'), self.fake_client.calls)
        self.assertEqual(self.tomb(crid)['stopped_prompt_id'], 'comfy-late')

    def test_the_watcher_ends_when_the_last_tombstone_expired_without_an_engine_call(self):
        with self.fast_watcher():
            job, crid = self.sending('v1x')
            self.assertTrue(self.api._v4_give_up_sending(self.ledger(job), 'submission_unknown', None).is_terminal)
            self.assertIsNotNone(self.watcher())
            self.api._vq_tomb_exec('UPDATE take_tombstones SET given_up_at = ?', (time.time() - self.api._VQ_TOMB_KEEP_SECONDS - 1,))
            self.fake_client.queue_result['queue_pending'] = [[9, 'comfy-late', {}, {'studio': {'client_request_id': crid}}, []]]
            self.assertTrue(self.wait_for(lambda: self.watcher() is None))
        self.assertEqual(self.cancels(), [])
        self.assertIsNone(self.tomb(crid))

    def test_an_unreachable_engine_is_looked_at_again_at_the_low_rate_never_in_a_tight_loop(self):
        looks = []

        async def down():
            looks.append(time.monotonic())
            raise ConnectionRefusedError('ComfyUI is not running')
        with self.fast_watcher():
            job, crid = self.sending('v1u')
            real_queue = self.fake_client.queue
            self.fake_client.queue = down
            self.assertTrue(self.api._v4_give_up_sending(self.ledger(job), 'submission_unknown', None).is_terminal)
            time.sleep(1.0)
            self.assertIsNotNone(self.watcher(), 'an unreachable engine ends nothing')
            self.assertGreaterEqual(len(looks), 2)
            self.assertLessEqual(len(looks), int(1.0 / FAST) + 2, 'a tight loop')
            self.fake_client.queue = real_queue
            self.fake_client.queue_result['queue_pending'] = [[9, 'comfy-late', {}, {'studio': {'client_request_id': crid}}, []]]
            self.assertTrue(self.wait_for(lambda: self.watcher() is None))
        self.assertIn(('cancel_prompt', 'comfy-late'), self.fake_client.calls)


# --- H16: no receipt, no promise ---------------------------------------------------------------------------------------
class TestH16UnansweredStop(_V1):
    def test_a_stop_of_a_started_take_interrupted_before_its_answer_is_not_kept_and_stop_again_cancels(self):
        """OUT of the durable-cancel promise (owner decision): the ordinary ledger cancel every take has used since
        Interrupted before it answered, nothing was acknowledged and nothing is kept; the take runs on. The artist presses
        Stop again, and that cancel is carried out. The texts say exactly that."""
        job = self.submit('v1-started-cancel')['details']['id']
        self.assertEqual(self.api._vq_get(job)['state'], 'started')
        prompt = self.ledger(job).provider_job_id
        entered = asyncio.Event()

        async def hold(request):
            entered.set()
            await asyncio.Event().wait()

        async def interrupted():
            with mock.patch.object(self.api, '_cancel_route_before_line', hold):
                task = asyncio.create_task(self.api._cancel_route(self.api.CancelRequest(id=job, expected_project_id=None)))
                await asyncio.wait_for(entered.wait(), 10)
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    return None
                return task.result()
        self.assertIsNone(asyncio.run(interrupted()), 'no receipt was returned')
        self.assertEqual(self.api._vq_get(job)['cancel_requested'], 0, 'an unanswered Stop is not kept')
        self.assertEqual(self.ledger_state(job), ('queued', prompt))
        self.assertEqual(self.cancels(), [])
        again = asyncio.run(self.api._cancel_route(self.api.CancelRequest(id=job, expected_project_id=None)))
        self.assertEqual(again['details']['status'], 'cancelled', again)
        self.assertEqual(self.cancels(), [('cancel_prompt', prompt)])
        tools = (Path(__file__).resolve().parents[2] / 'backend' / 'film-suite' / 'agent_tools.py').read_text(encoding='utf-8')
        cancel = next(line for line in tools.splitlines() if '"continuo_video_cancel"' in line)
        self.assertIn('A Stop that got no answer may or may not have been kept: check the take and press Stop again if it still runs', cancel)


# --- H15 part 2: the words ---------------------------------------------------------------------------------------------
class TestV1Texts(_V1):
    ROOT = Path(__file__).resolve().parents[2]

    def texts(self):
        tools = (self.ROOT / 'backend' / 'film-suite' / 'agent_tools.py').read_text(encoding='utf-8')
        submit = next(line for line in tools.splitlines() if '"continuo_video_submit"' in line)
        cancel = next(line for line in tools.splitlines() if '"continuo_video_cancel"' in line)
        data = json.loads((self.ROOT / 'scripts' / 'catalog-disclosures.json').read_text(encoding='utf-8'))
        line = next(entry for entry in data['background_workers'] if entry.startswith('video-take line'))
        api = self.api
        return {'submit': submit, 'cancel': cancel, 'disclosure': line, 'pending': api._VQ_CANCEL_PENDING_TEXT,
                'lost': api.V4_LOST_SUBMIT_CAUSE, 'late_stopped': api.V4_LATE_COPY_STOPPED,
                'late_ended': api.V4_LATE_COPY_ENDED, 'late_pending': api.V4_LATE_COPY_PENDING}

    def test_no_text_promises_more_than_best_effort(self):
        for name, text in self.texts().items():
            for claim in ('is stopped', 'cannot fail', 'up to five minutes', 'arrives later it is', 'is cancelled there',
                          'stopped there', 'later is cancelled'):
                self.assertNotIn(claim, text, name)

    def test_each_required_fact_is_said_where_the_artist_reads_it(self):
        t = self.texts()
        lost = 'is checked while Hermes is running and ComfyUI answers; that can take longer than five minutes'
        late = 'Hermes then tries to stop it. A copy that already finished cannot be undone, and its output stays in ComfyUI.'
        window = ("Hermes remembers a given-up take for 24 hours and looks in ComfyUI's queue and its last 100 history"
                  ' entries; a copy outside that can be missed. A later take can reach ComfyUI before an earlier delayed one.')
        media = 'Media already uploaded to ComfyUI are not deleted.'
        restart = 'A Hermes process that stops responding entirely needs a restart; the line then continues from where it was.'
        stop = 'A Stop that got no answer may or may not have been kept: check the take and press Stop again if it still runs.'
        for fact in (lost, 'A late submission may start before Hermes sees it; ' + late, window, media, restart, stop):
            self.assertEqual(t['disclosure'].count(fact), 1, fact)
        for fact in (lost, late, window, media):
            self.assertEqual(t['submit'].count(fact), 1, fact)
        for fact in (late, restart, stop):
            self.assertEqual(t['cancel'].count(fact), 1, fact)
        self.assertIn('tries to stop it', t['pending'])
        self.assertIn('cannot be undone', t['pending'])
        self.assertIn('did not list the take', t['lost'])
        self.assertIn('tries to stop it', t['lost'])
        self.assertIn('cannot be undone', t['late_ended'])
        self.assertIn('stays in ComfyUI', t['late_ended'])
        self.assertIn('24 hours', t['late_pending'])


def child_main():
    mode, barrier, line_path, ledger_path = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4])
    fixture, api = _child_fixture(line_path, ledger_path)
    if mode == 'restart-step':  # a restarted Hermes: its starter's first step (startup wakes it) runs the tombstone pass
        FileEngine(barrier / 'engine.json').install(fixture.fake_client)
        getattr(api, '_VQ_TOMB_STATE', {})['looked'] = 0.0
        asyncio.run(api._vq_step())
        print(json.dumps({'cancels': [c[1] for c in fixture.fake_client.calls if c[0] == 'cancel_prompt']}))


if __name__ == '__main__':
    child_main()


def test_r10_b4_texts_claim_nothing_unknown():
    """r10 B4-1/B4-2: an unreadable ledger after the submit limit does not claim ComfyUI refused the take, and an
    unanswered Stop is not claimed to be lost (a waiting take's Stop can already be kept)."""
    root = Path(__file__).resolve().parents[2]
    submit = (root / "backend/film-suite/dashboard/routes/generation/managed_submit_1.py").read_text(encoding="utf-8")
    start = submit.index("V4_SUBMIT_UNREAD_CAUSE")
    unread = submit[start:submit.index("\n\n", start)]
    assert "did not take" not in unread and "could not read whether ComfyUI took it" in unread
    for rel in ("backend/film-suite/agent_tools.py", "scripts/catalog-disclosures.json"):
        text = (root / rel).read_text(encoding="utf-8")
        assert "got no answer is not kept" not in text, rel
        assert text.count("A Stop that got no answer may or may not have been kept") == 1, rel
