"""Edit/create permission tests run against the actual Rust command door."""
import json
import unittest
import tempfile
from pathlib import Path
from capability.tests.native_support import native_tool

PLUGINS = Path(__file__).resolve().parents[1]

class EditPluginTest(unittest.TestCase):
    def test_read_only_room_cannot_edit_or_create(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / 'notes.txt'
            target.write_text('alpha', encoding='utf-8')
            with native_tool(PLUGINS / 'edit_plugin.py', root, 'read-only') as load:
                edited = load({'file_path':'notes.txt','old_string':'alpha','new_string':'beta'})
            with native_tool(PLUGINS / 'str_replace_editor_plugin.py', root, 'read-only') as load:
                created = load({'command':'create','path':'new.txt','file_text':'new'})
            self.assertFalse(edited['success'], edited)
            self.assertFalse(created['success'], created)
            self.assertEqual(target.read_text(encoding='utf-8'), 'alpha')
            self.assertFalse((root / 'new.txt').exists())

    def test_create_does_not_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / 'notes.txt'
            target.write_text('keep', encoding='utf-8')
            with native_tool(PLUGINS / 'str_replace_editor_plugin.py', root) as load:
                payload = load({'command':'create','path':'notes.txt','file_text':'replace'})
            self.assertFalse(payload['success'], payload)
            self.assertEqual(target.read_text(encoding='utf-8'), 'keep')
