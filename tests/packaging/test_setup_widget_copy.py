# SPDX-License-Identifier: MIT
"""rasklad-setup puts a plain copy of the bar widget in ~/.config/omarchy/plugins.

Omarchy 4.6 skips a plugin folder that is a symlink or holds one. In a
temporary XDG_CONFIG_HOME and XDG_STATE_HOME, with a stand-in package folder:
the user's own files are never touched.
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

    def run_quiet(self, fn, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = fn(*args)
        return code, out.getvalue()

    def check(self):
        self.setup.fcitx = self.fake.bus
        return self.run_quiet(self.setup.check)[1]

    def assert_our_copy(self):
        self.assertFalse(self.plugin.is_symlink())
        self.assertTrue(self.plugin.is_dir())
        self.assertEqual([p for p in self.plugin.rglob('*') if p.is_symlink()], [])
        self.assertEqual(self.setup.tree_digest(str(self.plugin)), self.setup.tree_digest(str(self.package)))
        self.assertEqual(self.setup.load_state()['widget'], self.setup.tree_digest(str(self.package)))
        # No hidden working folders left beside it.
        self.assertEqual(sorted(p.name for p in self.plugin.parent.iterdir()), ['rasklad.layout'])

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

    def test_hand_made_copy_in_place_of_our_link_is_adopted(self):
        # What a user does by hand after Omarchy 4.6 drops the linked widget.
        self.plugin.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(self.package, self.plugin)
        state = self.setup.new_state()
        state['link'] = self.setup.WIDGET
        self.setup.save_state(state)
        self.assertEqual(self.install(self.fake)[0], 0)
        self.assert_our_copy()
        self.assertIsNone(self.setup.load_state()['link'])

    def test_someone_elses_folder_is_left_alone(self):
        self.plugin.mkdir(parents=True)
        (self.plugin / 'manifest.json').write_text('{"id": "mine"}\n')
        self.assertRegex(self.check(), r'other\s+bar-widget-link')
        code, out = self.install(self.fake)
        self.assertRegex(out, r'other\s+bar-widget-link')
        self.assertEqual((self.plugin / 'manifest.json').read_text(), '{"id": "mine"}\n')
        self.assertFalse(Path(self.setup.STATE_FILE).exists() and self.setup.load_state().get('widget'))

    def test_a_link_inside_the_folder_is_not_ours(self):
        self.assertEqual(self.install(self.fake)[0], 0)
        (self.plugin / 'RaskladLayout.qml').unlink()
        (self.plugin / 'RaskladLayout.qml').symlink_to(self.package / 'RaskladLayout.qml')
        self.assertIsNone(self.setup.tree_digest(str(self.plugin)))
        self.assertRegex(self.check(), r'other\s+bar-widget-link')

    def test_revert_removes_only_our_copy(self):
        self.assertEqual(self.install(self.fake)[0], 0)
        self.setup.fcitx = self.fake.bus
        code, out = self.run_quiet(self.setup.revert)
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r'removed\s+bar-widget-link')
        self.assertFalse(os.path.lexists(self.plugin))
        self.assertFalse(Path(self.setup.STATE_FILE).exists())

    def test_revert_keeps_an_edited_copy(self):
        self.assertEqual(self.install(self.fake)[0], 0)
        (self.plugin / 'RaskladLayout.qml').write_text('// my own change\n')
        self.setup.fcitx = self.fake.bus
        code, out = self.run_quiet(self.setup.revert)
        self.assertEqual(code, 1)
        self.assertRegex(out, r'changed\s+bar-widget-link')
        self.assertEqual((self.plugin / 'RaskladLayout.qml').read_text(), '// my own change\n')

    def test_revert_keeps_the_copy_while_the_bar_uses_it(self):
        self.assertEqual(self.install(self.fake)[0], 0)
        Path(self.setup.SHELL_JSON).write_text(json.dumps({'bar': {'layout': {'right': [{'id': 'rasklad.layout'}]}}}))
        self.setup.fcitx = self.fake.bus
        code, out = self.run_quiet(self.setup.revert)
        self.assertEqual(code, 1)
        self.assertRegex(out, r'kept\s+bar-widget-link')
        self.assert_our_copy()

    def test_revert_without_record_lists_the_copy(self):
        self.assertEqual(self.install(self.fake)[0], 0)
        Path(self.setup.STATE_FILE).unlink()
        code, out = self.run_quiet(self.setup.revert)
        self.assertEqual(code, 1)
        self.assertRegex(out, r'untracked\s+rasklad\.layout')
        self.assertTrue(self.plugin.is_dir())  # nothing guessed

    def test_state_rejects_a_bad_widget_hash(self):
        state = self.setup.new_state()
        state['widget'] = '../not-a-hash'
        Path(self.setup.STATE_DIR).mkdir(parents=True, exist_ok=True)
        Path(self.setup.STATE_FILE).write_text(json.dumps(state))
        with self.assertRaises(self.setup.Refused):
            self.setup.load_state()


if __name__ == '__main__':
    unittest.main()
