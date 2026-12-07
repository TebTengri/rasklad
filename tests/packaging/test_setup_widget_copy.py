# SPDX-License-Identifier: MIT
"""SYS-286: rasklad-setup puts a plain copy of the bar widget in
~/.config/omarchy/plugins (Omarchy 4.6 skips a plugin folder that is a symlink
or holds one), and never removes anything that is not exactly its own copy.

In a temporary XDG_CONFIG_HOME and XDG_STATE_HOME, with a stand-in package
folder: the user's own files are never touched.
"""
import contextlib
import io
import json
import os
import shutil
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_setup_layouts import Base, FakeFcitx, load_setup  # noqa: E402

STUBS = ('lua_ok', 'hypr_errors', 'hypr_running', 'hypr_session', 'run', 'hypr_reloaded',
         'bindings_plan', 'shell_plan')


class Crash(BaseException):
    """Stands for the process dying at that point."""


class WidgetCopy(Base):
    def setUp(self):
        super().setUp()
        # Base stubs link_state; here it is the real one, with Base's other stubs.
        real = load_setup(self.tmp.name)
        for name in STUBS:
            setattr(real, name, getattr(self.setup, name))
        self.setup = real
        self.package = Path(self.tmp.name) / 'usr' / 'rasklad.layout'
        (self.package / 'i18n').mkdir(parents=True)
        (self.package / 'manifest.json').write_text('{"id": "rasklad.layout"}\n')
        (self.package / 'RaskladLayout.qml').write_text('// widget 1\n')
        (self.package / 'i18n' / 'en.json').write_text('{}\n')
        (self.package / 'i18n' / 'ru.json').write_text('{}\n')
        self.setup.WIDGET = str(self.package)
        self.plugin = Path(self.setup.PLUGIN_LINK)
        self.hypr('us', options='compose:caps')  # nothing to do in input.lua
        self.fake = FakeFcitx([('keyboard-us', ''), ('keyboard-ru', '')])
        self.setup.fcitx = self.fake.bus

    def quiet(self, fn, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = fn(*args)
        return code, out.getvalue()

    def check(self):
        return self.quiet(self.setup.check)[1]

    def revert(self):
        return self.quiet(self.setup.revert)

    def beside(self):
        return sorted(p.name for p in self.plugin.parent.iterdir())

    def record(self, path):
        return self.setup.record_of(str(path))

    def assert_our_copy(self):
        self.assertFalse(self.plugin.is_symlink())
        self.assertEqual([p for p in self.plugin.rglob('*') if p.is_symlink()], [])
        rec = self.record(self.plugin)
        self.assertTrue(self.setup.same_content(rec, self.record(self.package)))
        self.assertTrue(self.setup.same_folder(rec, self.setup.load_state()['widget']))
        self.assertIsNone(self.setup.load_state().get('pending'))
        self.assertEqual(self.beside(), ['rasklad.layout'])  # no hidden folders left

    # --- install --------------------------------------------------------------

    def test_install_makes_a_plain_copy(self):
        code, out = self.install(self.fake)
        self.assertEqual(code, 0, out)
        self.assertIn('+ copy', out)
        self.assert_our_copy()
        self.assertEqual(oct(self.plugin.stat().st_mode & 0o777), '0o755')
        self.assertRegex(self.check(), r'ok\s+bar-widget-link')
        code, out = self.install(self.fake)
        self.assertEqual((code, out.strip()), (0, 'Nothing to change.'))

    def test_old_link_is_replaced_by_a_copy(self):
        self.plugin.parent.mkdir(parents=True, exist_ok=True)
        self.plugin.symlink_to(self.package)
        state = self.setup.new_state()
        state['link'] = self.setup.WIDGET
        self.setup.save_state(state)
        self.assertRegex(self.check(), r'missing\s+bar-widget-link\s+a link from an older Rasklad')
        code, out = self.install(self.fake)
        self.assertEqual(code, 0, out)
        self.assertIn('replace the link', out)
        self.assert_our_copy()
        self.assertIsNone(self.setup.load_state()['link'])

    def test_copy_from_an_older_package_is_updated(self):
        self.assertEqual(self.install(self.fake)[0], 0)
        (self.package / 'RaskladLayout.qml').write_text('// widget 2\n')  # pacman -Syu
        self.assertRegex(self.check(), r'missing\s+bar-widget-link\s+the widget copy is from an older')
        code, out = self.install(self.fake)
        self.assertEqual(code, 0, out)
        self.assertIn('update the copy', out)
        self.assertEqual((self.plugin / 'RaskladLayout.qml').read_text(), '// widget 2\n')
        self.assert_our_copy()

    def test_hand_made_copy_in_place_of_our_link_is_adopted_and_reverted(self):
        # What a user does by hand after Omarchy 4.6 drops the linked widget.
        self.plugin.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(self.package, self.plugin)
        state = self.setup.new_state()
        state['link'] = self.setup.WIDGET
        self.setup.save_state(state)
        self.assertEqual(self.install(self.fake)[0], 0)
        self.assert_our_copy()
        self.assertIsNone(self.setup.load_state()['link'])
        code, out = self.revert()
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.lexists(self.plugin))

    def answer_install(self, answer):
        self.setup.input = lambda prompt='': answer
        isatty = sys.stdin.isatty
        sys.stdin.isatty = lambda: True
        try:
            return self.quiet(self.setup.install, False)
        finally:
            sys.stdin.isatty = isatty

    def test_copy_with_no_state_is_offered_then_kept_up_to_date(self):
        # SYS-296: the state was lost (or never written) and the folder equals
        # the package. Shown as ok, it would never be recorded, and the first
        # package update would leave it behind as someone else's folder.
        self.plugin.parent.mkdir(parents=True)
        shutil.copytree(self.package, self.plugin)
        self.assertFalse(os.path.exists(self.setup.STATE_FILE))
        self.assertRegex(self.check(), r'missing\s+bar-widget-link\s+a copy Rasklad has no record of')
        code, out = self.answer_install('n')
        self.assertEqual(code, 0, out)
        self.assertIn('let Rasklad manage', out)
        self.assertIsNone(self.setup.load_state().get('widget'))
        self.assertRegex(self.check(), r'missing\s+bar-widget-link\s+a copy Rasklad has no record of')
        code, out = self.answer_install('y')
        self.assertEqual(code, 0, out)
        self.assert_our_copy()
        self.assertRegex(self.check(), r'ok\s+bar-widget-link')
        (self.package / 'RaskladLayout.qml').write_text('// widget 2\n')  # pacman -Syu
        self.assertRegex(self.check(), r'missing\s+bar-widget-link\s+the widget copy is from an older')
        self.assertEqual(self.install(self.fake)[0], 0)
        self.assertEqual((self.plugin / 'RaskladLayout.qml').read_text(), '// widget 2\n')
        self.assert_our_copy()

    def test_identical_copy_in_place_of_our_recorded_one_is_offered(self):
        self.assertEqual(self.install(self.fake)[0], 0)
        mine = self.plugin.parent / 'mine'  # made while ours exists: another inode
        shutil.copytree(self.package, mine)
        shutil.rmtree(self.plugin)
        mine.rename(self.plugin)
        self.assertRegex(self.check(), r'missing\s+bar-widget-link\s+a copy Rasklad has no record of')
        code, out = self.revert()  # not ours until the user agrees
        self.assertTrue((self.plugin / 'manifest.json').exists())

    def test_someone_elses_folder_is_left_alone(self):
        self.plugin.mkdir(parents=True)
        (self.plugin / 'manifest.json').write_text('{"id": "mine"}\n')
        self.assertRegex(self.check(), r'other\s+bar-widget-link')
        code, out = self.install(self.fake)
        self.assertRegex(out, r'other\s+bar-widget-link')
        self.assertEqual((self.plugin / 'manifest.json').read_text(), '{"id": "mine"}\n')
        self.assertIsNone(self.setup.load_state().get('widget'))

    def test_a_link_inside_the_folder_is_not_ours(self):
        self.assertEqual(self.install(self.fake)[0], 0)
        (self.plugin / 'RaskladLayout.qml').unlink()
        (self.plugin / 'RaskladLayout.qml').symlink_to(self.package / 'RaskladLayout.qml')
        self.assertIsNone(self.record(self.plugin))
        self.assertRegex(self.check(), r'other\s+bar-widget-link')

    def test_a_folder_that_appears_during_install_is_kept(self):
        made = self.setup.copy_widget

        def racing():
            result = made()
            self.plugin.mkdir()
            (self.plugin / 'mine.txt').write_text('x')
            return result
        self.setup.copy_widget = racing
        code, out = self.install(self.fake)
        self.assertEqual(code, 1, out)
        self.assertRegex(out, r'other\s+bar-widget-link')
        self.assertEqual(sorted(os.listdir(self.plugin)), ['mine.txt'])
        self.assertEqual(self.beside(), ['rasklad.layout'])
        self.assertIsNone(self.setup.load_state().get('pending'))

    def test_an_empty_folder_that_appears_during_install_is_not_replaced(self):
        made = self.setup.copy_widget

        def racing():
            result = made()
            self.plugin.mkdir()
            return result
        self.setup.copy_widget = racing
        code, out = self.install(self.fake)
        self.assertEqual(code, 1, out)
        self.assertEqual(os.listdir(self.plugin), [])  # still the one that appeared
        self.assertEqual(self.beside(), ['rasklad.layout'])

    def test_update_puts_back_a_copy_edited_during_the_swap(self):
        self.assertEqual(self.install(self.fake)[0], 0)
        (self.package / 'RaskladLayout.qml').write_text('// widget 2\n')
        made = self.setup.copy_widget

        def racing():
            result = made()
            (self.plugin / 'RaskladLayout.qml').write_text('// my edit\n')
            return result
        self.setup.copy_widget = racing
        code, out = self.install(self.fake)
        self.assertEqual(code, 1, out)
        self.assertEqual((self.plugin / 'RaskladLayout.qml').read_text(), '// my edit\n')
        self.assertEqual(self.beside(), ['rasklad.layout'])

    # --- interrupted runs -----------------------------------------------------

    def crash_at_swap(self, after):
        swap = self.setup.renameat2

        def dying(old, new, flags):
            if after:
                swap(old, new, flags)
            raise Crash()
        self.setup.renameat2 = dying
        with self.assertRaises(Crash):
            self.install(self.fake)
        self.setup.renameat2 = swap
        self.assertIsNotNone(self.setup.load_state()['pending'])

    def test_crash_before_the_swap_is_settled_by_the_next_run(self):
        self.crash_at_swap(after=False)
        self.assertEqual(len(self.beside()), 1)  # only the hidden new copy
        code, out = self.install(self.fake)
        self.assertEqual(code, 0, out)
        self.assert_our_copy()

    def test_crash_after_the_update_swap_is_settled_by_the_next_run(self):
        self.assertEqual(self.install(self.fake)[0], 0)
        (self.package / 'RaskladLayout.qml').write_text('// widget 2\n')
        self.crash_at_swap(after=True)
        code, out = self.install(self.fake)
        self.assertEqual(code, 0, out)
        self.assertEqual((self.plugin / 'RaskladLayout.qml').read_text(), '// widget 2\n')
        self.assert_our_copy()

    def test_crash_after_the_swap_then_revert(self):
        self.crash_at_swap(after=True)
        code, out = self.revert()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.beside(), [])

    # --- revert ---------------------------------------------------------------

    def test_revert_removes_only_our_copy(self):
        self.assertEqual(self.install(self.fake)[0], 0)
        code, out = self.revert()
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r'removed\s+bar-widget-link')
        self.assertEqual(self.beside(), [])
        self.assertFalse(Path(self.setup.STATE_FILE).exists())

    def test_revert_keeps_an_edited_copy(self):
        self.assertEqual(self.install(self.fake)[0], 0)
        (self.plugin / 'RaskladLayout.qml').write_text('// my own change\n')
        code, out = self.revert()
        self.assertEqual(code, 1)
        self.assertRegex(out, r'changed\s+bar-widget-link')
        self.assertEqual((self.plugin / 'RaskladLayout.qml').read_text(), '// my own change\n')

    def test_revert_keeps_an_identical_folder_the_user_put_there(self):
        self.assertEqual(self.install(self.fake)[0], 0)
        # Same bytes, another folder: made while ours still exists, so it cannot
        # get our inode number back (a file system may reuse a freed one).
        mine = self.plugin.parent / 'mine'
        shutil.copytree(self.package, mine)
        shutil.rmtree(self.plugin)
        mine.rename(self.plugin)
        code, out = self.revert()
        self.assertEqual(code, 1)
        self.assertRegex(out, r'changed\s+bar-widget-link')
        self.assertTrue((self.plugin / 'manifest.json').exists())

    def test_revert_keeps_an_added_empty_folder(self):
        self.assertEqual(self.install(self.fake)[0], 0)
        (self.plugin / 'notes').mkdir()
        code, out = self.revert()
        self.assertEqual(code, 1)
        self.assertTrue((self.plugin / 'notes').is_dir())

    def test_nothing_is_removed_from_a_folder_with_an_added_file(self):
        self.assertEqual(self.install(self.fake)[0], 0)
        rec = self.setup.load_state()['widget']
        (self.plugin / 'late.txt').write_text('mine')
        self.assertFalse(self.setup.remove_folder(str(self.plugin), rec))
        self.assertEqual(sorted(os.listdir(self.plugin)), ['RaskladLayout.qml', 'i18n', 'late.txt', 'manifest.json'])

    def test_a_removal_that_stopped_midway_is_finished(self):
        self.assertEqual(self.install(self.fake)[0], 0)
        rec = self.setup.load_state()['widget']
        (self.plugin / 'manifest.json').unlink()  # removed before the stop
        (self.plugin / 'i18n' / 'en.json').unlink()
        self.assertTrue(self.setup.remove_folder(str(self.plugin), rec))
        self.assertFalse(self.plugin.exists())

    def test_revert_keeps_the_copy_while_the_bar_uses_it(self):
        self.assertEqual(self.install(self.fake)[0], 0)
        Path(self.setup.SHELL_JSON).write_text(json.dumps({'bar': {'layout': {'right': [{'id': 'rasklad.layout'}]}}}))
        code, out = self.revert()
        self.assertEqual(code, 1)
        self.assertRegex(out, r'kept\s+bar-widget-link')
        self.assert_our_copy()

    def test_revert_without_record_lists_the_copy(self):
        self.assertEqual(self.install(self.fake)[0], 0)
        Path(self.setup.STATE_FILE).unlink()
        code, out = self.revert()
        self.assertEqual(code, 1)
        self.assertRegex(out, r'untracked\s+rasklad\.layout')
        self.assertTrue(self.plugin.is_dir())  # nothing guessed

    def test_revert_without_record_ignores_an_unreadable_folder(self):
        self.setup.WIDGET = str(Path(self.tmp.name) / 'no-package')
        self.plugin.mkdir(parents=True)
        (self.plugin / 'link').symlink_to('/etc/hostname')
        self.assertNotIn(str(self.plugin), self.setup.untracked_traces())

    # --- second review round ---------------------------------------------------

    def hand_copy(self):
        self.plugin.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(self.package, self.plugin)
        state = self.setup.new_state()
        state['link'] = self.setup.WIDGET
        self.setup.save_state(state)

    def test_hand_made_copy_is_offered_and_a_no_keeps_it_unclaimed(self):
        self.hand_copy()
        self.assertRegex(self.check(), r'missing\s+bar-widget-link\s+a copy Rasklad has no record of')
        self.setup.input = lambda prompt='': 'n'
        isatty = sys.stdin.isatty
        sys.stdin.isatty = lambda: True
        try:
            code, out = self.quiet(self.setup.install, False)
        finally:
            sys.stdin.isatty = isatty
        self.assertEqual(code, 0, out)
        self.assertIn('let Rasklad manage', out)
        self.assertIsNone(self.setup.load_state()['widget'])
        code, out = self.revert()  # the old link record never lets it remove the folder
        self.assertTrue((self.plugin / 'manifest.json').exists())

    def test_crash_in_the_middle_of_revert_is_settled_by_the_next_revert(self):
        self.assertEqual(self.install(self.fake)[0], 0)
        swap = self.setup.renameat2

        def dying(old, new, flags, *dirs):
            swap(old, new, flags, *dirs)
            raise Crash()
        self.setup.renameat2 = dying
        with self.assertRaises(Crash):
            self.revert()
        self.setup.renameat2 = swap
        self.assertIsNotNone(self.setup.load_state()['trash'])
        code, out = self.revert()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.beside(), [])  # the hidden copy is gone too

    def test_crash_after_exchanging_out_an_edited_copy_puts_it_back(self):
        self.assertEqual(self.install(self.fake)[0], 0)
        (self.package / 'RaskladLayout.qml').write_text('// widget 2\n')
        made, swap = self.setup.copy_widget, self.setup.renameat2

        def editing():
            result = made()
            (self.plugin / 'RaskladLayout.qml').write_text('// my edit\n')
            return result

        def dying(old, new, flags, *dirs):
            swap(old, new, flags, *dirs)
            raise Crash()
        self.setup.copy_widget, self.setup.renameat2 = editing, dying
        with self.assertRaises(Crash):
            self.install(self.fake)
        self.setup.copy_widget, self.setup.renameat2 = made, swap
        code, out = self.install(self.fake)  # recovery runs first
        self.assertIn('put back', out)
        self.assertEqual((self.plugin / 'RaskladLayout.qml').read_text(), '// my edit\n')
        self.assertEqual(self.beside(), ['rasklad.layout'])
        self.assertIsNone(self.setup.load_state()['pending'])

    def test_a_folder_with_an_edited_file_is_left_whole(self):
        self.assertEqual(self.install(self.fake)[0], 0)
        rec = self.setup.load_state()['widget']
        (self.plugin / 'RaskladLayout.qml').write_text('// saved over\n')
        self.assertFalse(self.setup.remove_folder(str(self.plugin), rec))
        self.assertEqual(sorted(os.listdir(self.plugin)), ['RaskladLayout.qml', 'i18n', 'manifest.json'])
        self.assertEqual((self.plugin / 'RaskladLayout.qml').read_text(), '// saved over\n')

    def test_pending_survives_a_config_path_with_a_dot(self):
        dotted = str(self.plugin.parent.parent.parent) + '/./config'
        os.environ['XDG_CONFIG_HOME'] = dotted
        setup = load_setup(self.tmp.name)
        os.environ['XDG_CONFIG_HOME'] = dotted  # load_setup sets its own
        setup.PLUGIN_LINK = os.path.join(dotted, 'omarchy', 'plugins', 'rasklad.layout')
        setup.WIDGET = str(self.package)
        tmp, rec = setup.copy_widget()
        self.assertTrue(setup.valid_record(dict(rec, path=tmp), pending=True))
        setup.remove_folder(tmp, rec)

    # --- third review round ----------------------------------------------------

    def test_interrupted_revert_puts_back_a_copy_edited_before_the_move(self):
        self.assertEqual(self.install(self.fake)[0], 0)
        swap = self.setup.renameat2

        def edit_then_die(old, new, flags, *dirs):
            (self.plugin / 'RaskladLayout.qml').write_text('// my edit\n')  # after the first check
            swap(old, new, flags, *dirs)
            raise Crash()
        self.setup.renameat2 = edit_then_die
        with self.assertRaises(Crash):
            self.revert()
        self.setup.renameat2 = swap
        code, out = self.revert()
        self.assertIn('put back', out)
        self.assertEqual(sorted(p.name for p in self.plugin.rglob('*')),
                         ['RaskladLayout.qml', 'en.json', 'i18n', 'manifest.json', 'ru.json'])
        self.assertEqual((self.plugin / 'RaskladLayout.qml').read_text(), '// my edit\n')
        self.assertEqual(self.beside(), ['rasklad.layout'])

    # --- fourth review round ---------------------------------------------------

    def test_a_link_made_by_hand_is_replaced_by_a_copy(self):
        # The old INSTALL.md: ln -s, no record of rasklad-setup at all.
        self.plugin.parent.mkdir(parents=True, exist_ok=True)
        self.plugin.symlink_to(self.package)
        self.assertRegex(self.check(), r'missing\s+bar-widget-link\s+a link from an older Rasklad')
        code, out = self.install(self.fake)
        self.assertEqual(code, 0, out)
        self.assert_our_copy()

    def test_revert_leaves_a_link_it_did_not_make(self):
        self.plugin.parent.mkdir(parents=True, exist_ok=True)
        self.plugin.symlink_to(self.package)
        state = self.setup.new_state()
        state['widget'] = {'dev': 1, 'ino': 2, 'dirs': [], 'files': {'manifest.json': 'a' * 64}}
        self.setup.save_state(state)
        code, out = self.revert()
        self.assertTrue(self.plugin.is_symlink())

    def test_revert_puts_back_before_it_forgets(self):
        self.assertEqual(self.install(self.fake)[0], 0)
        swap = self.setup.renameat2
        calls = []

        def edit_on_move(old, new, flags, *dirs):
            calls.append(new)
            if len(calls) == 1:
                swap(old, new, flags, *dirs)
                (Path(new) / 'RaskladLayout.qml').write_text('// my edit\n')
                return
            # Putting it back: the trash entry must still be there.
            self.assertIsNotNone(self.setup.load_state()['trash'])
            swap(old, new, flags, *dirs)
        self.setup.renameat2 = edit_on_move
        code, out = self.revert()
        self.assertEqual(code, 1)
        self.assertEqual((self.plugin / 'RaskladLayout.qml').read_text(), '// my edit\n')
        self.assertIsNone(self.setup.load_state()['trash'])

    # --- fifth review round ----------------------------------------------------

    def test_edited_copy_goes_back_when_the_new_one_vanished(self):
        self.assertEqual(self.install(self.fake)[0], 0)
        (self.package / 'RaskladLayout.qml').write_text('// widget 2\n')
        (self.plugin / 'RaskladLayout.qml').write_text('// my edit\n')
        # Edited, so --check calls it other and --install would not touch it;
        # drive the swap directly, as a run that raced the edit would.
        swap = self.setup.renameat2
        calls = []

        def vanishing(old, new, flags, *dirs):
            calls.append(flags)
            swap(old, new, flags, *dirs)
            if len(calls) == 1:  # after the exchange: the new copy disappears
                shutil.rmtree(new)
        self.setup.renameat2 = vanishing
        state = self.setup.load_state()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(self.setup.put_widget(state, 'outdated'))
        self.assertEqual((self.plugin / 'RaskladLayout.qml').read_text(), '// my edit\n')
        self.assertEqual(self.beside(), ['rasklad.layout'])

    def test_a_copy_cut_short_leaves_nothing_behind(self):
        real_fdopen = os.fdopen
        writes = []

        def full_disk(fd, *args, **kw):
            f = real_fdopen(fd, *args, **kw)
            if 'w' in (args[0] if args else kw.get('mode', '')):
                writes.append(1)
                if len(writes) == 2:
                    def write(data):
                        raise OSError(28, 'No space left on device')
                    f.write = write
            return f
        self.setup.os.fdopen = full_disk
        try:
            with self.assertRaises(OSError):
                self.setup.copy_widget()
        finally:
            self.setup.os.fdopen = real_fdopen
        self.assertEqual(self.beside(), [])

    # --- sixth review round ----------------------------------------------------

    def test_an_io_error_on_the_way_back_names_the_hidden_folder(self):
        self.assertEqual(self.install(self.fake)[0], 0)
        (self.plugin / 'RaskladLayout.qml').write_text('// my edit\n')
        swap = self.setup.renameat2
        calls = []

        def failing_back(old, new, flags, *dirs):
            calls.append(old)
            if len(calls) == 2:
                raise OSError(5, 'Input/output error', new)
            swap(old, new, flags, *dirs)
        self.setup.renameat2 = failing_back
        state = self.setup.load_state()
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(OSError):
            self.setup.put_widget(state, 'outdated')
        hidden = [n for n in self.beside() if n.startswith('.')]
        self.assertEqual(len(hidden), 1)
        self.assertIn(hidden[0], out.getvalue())
        self.assertEqual((self.plugin.parent / hidden[0] / 'RaskladLayout.qml').read_text(), '// my edit\n')

    def test_a_full_disk_when_recording_leaves_no_hidden_copy(self):
        save = self.setup.save_state

        def full(state):
            raise OSError(28, 'No space left on device')
        self.setup.save_state = full
        state = self.setup.new_state()
        with self.assertRaises(OSError):
            self.setup.put_widget(state, 'missing')
        self.setup.save_state = save
        self.assertEqual(self.beside(), [])

    # --- seventh review round --------------------------------------------------

    def btrfs_reboot(self):
        # Btrfs gives a subvolume a new anonymous device number after a reboot.
        state = self.setup.load_state()
        state['widget']['dev'] += 1
        self.setup.save_state(state)

    def test_our_copy_is_still_ours_after_the_device_number_changes(self):
        self.assertEqual(self.install(self.fake)[0], 0)
        self.btrfs_reboot()
        (self.package / 'RaskladLayout.qml').write_text('// widget 2\n')
        self.assertRegex(self.check(), r'missing\s+bar-widget-link\s+the widget copy is from an older')
        code, out = self.install(self.fake)
        self.assertEqual(code, 0, out)
        self.assert_our_copy()
        self.btrfs_reboot()
        code, out = self.revert()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.beside(), [])

    # --- state ----------------------------------------------------------------

    def test_state_rejects_bad_widget_records(self):
        good = {'dev': 1, 'ino': 2, 'dirs': ['i18n'], 'files': {'manifest.json': 'a' * 64}}
        bad = [
            '../not-a-record',
            dict(good, files={'../escape': 'a' * 64}),
            dict(good, files={'/etc/passwd': 'a' * 64}),
            dict(good, dirs=['..']),
            dict(good, ino=True),
            dict(good, files={}),
        ]
        Path(self.setup.STATE_DIR).mkdir(parents=True, exist_ok=True)
        for record in bad:
            state = self.setup.new_state()
            state['widget'] = record
            Path(self.setup.STATE_FILE).write_text(json.dumps(state))
            with self.assertRaises(self.setup.Refused, msg=repr(record)):
                self.setup.load_state()
        state = self.setup.new_state()
        state['pending'] = dict(good, path='/tmp/elsewhere')
        Path(self.setup.STATE_FILE).write_text(json.dumps(state))
        with self.assertRaises(self.setup.Refused):
            self.setup.load_state()
        state['widget'], state['pending'] = good, None
        Path(self.setup.STATE_FILE).write_text(json.dumps(state))
        self.assertEqual(self.setup.load_state()['widget'], good)


if __name__ == '__main__':
    unittest.main()
