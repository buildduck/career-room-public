"""Read legacy SQLite archives from literal paths without modifying their files."""
from contextlib import chdir, closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import importers


class ImportPathBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='career-import-path-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    def snapshot(self):
        return {
            path.relative_to(self.root).as_posix(): (
                None if path.is_dir() else hashlib.sha256(path.read_bytes()).hexdigest()
            )
            for path in self.root.rglob('*')
        }

    def assert_archive_read_only(self, folder, *, relative=False):
        memory = self.root / folder / 'career-memory'
        memory.mkdir(parents=True)
        database = memory / 'store.sqlite3'
        expected = {
            'sources': [{'id': 'synthetic-source', 'path': '가상 경험 원문.md'}],
            'facts': [{'id': 'synthetic-fact', 'text': '가상 자료의 원문을 보존합니다.'}],
            'entities': [{'id': 'synthetic-person', 'name': '가상 사용자'}],
            'relations': [{'id': 'synthetic-relation', 'predicate': '가상 관계'}],
        }
        with closing(sqlite3.connect(database)) as connection:
            connection.execute('CREATE TABLE records(kind TEXT, data TEXT)')
            connection.executemany(
                'INSERT INTO records VALUES(?, ?)',
                [(kind, json.dumps(row, ensure_ascii=False))
                 for kind, rows in expected.items() for row in rows],
            )
            connection.commit()
        database.chmod(0o444)
        # Restore the Windows read-only attribute before TemporaryDirectory cleanup.
        self.addCleanup(database.chmod, 0o600)
        before = self.snapshot()
        connect = sqlite3.connect

        def check_read_only(*args, **kwargs):
            connection = connect(*args, **kwargs)
            try:
                # Test the real connection's behavior, independent of URI spelling
                # and the host's interpretation of file permission bits.
                with self.assertRaises(sqlite3.OperationalError) as denied:
                    connection.execute('CREATE TABLE forbidden_write(value TEXT)')
                self.assertEqual(denied.exception.sqlite_errorcode, sqlite3.SQLITE_READONLY)
            except BaseException:
                connection.close()
                raise
            return connection

        supplied = memory.relative_to(self.root) if relative else memory
        # Keep the relative-path case on the same drive as its synthetic archive.
        with chdir(self.root), patch('importers.sqlite3.connect', side_effect=check_read_only):
            actual = importers.read_v04(supplied)
        self.assertEqual(actual, expected)
        # Includes the parent path where a truncated SQLite URI could create a file.
        self.assertEqual(self.snapshot(), before)

    def test_non_ascii_and_spaces(self):
        self.assert_archive_read_only('가상 경력 자료 공백')

    def test_literal_hash(self):
        self.assert_archive_read_only('가상 자료 #1')

    def test_literal_percent(self):
        self.assert_archive_read_only('가상 자료 100%')

    def test_percent_encoded_looking_name_stays_literal(self):
        self.assert_archive_read_only('가상 자료 %20')

    @unittest.skipIf(os.name == 'nt', "Windows filenames cannot contain '?'")
    def test_literal_question_mark(self):
        self.assert_archive_read_only('가상 자료 ?1')

    def test_relative_path_with_hash_and_percent(self):
        self.assert_archive_read_only('가상 자료 # %20', relative=True)


if __name__ == '__main__':
    unittest.main()
