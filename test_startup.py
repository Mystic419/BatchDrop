"""Isolated Windows startup tests. Never register a real sign-in action."""
import unittest
from unittest.mock import MagicMock, patch

import startup


class StartupTests(unittest.TestCase):
    def setUp(self):
        self.reg=MagicMock(REG_SZ=1,KEY_QUERY_VALUE=1,KEY_SET_VALUE=2)
        self.enterContext(patch.object(startup,"winreg",self.reg))
        self.expected='"C:\\Program Files\\Python\\pythonw.exe" "D:\\My App\\BatchDrop.pyw" --start-in-tray'
        self.enterContext(patch.object(startup,"command",return_value=self.expected))

    def test_read_only_and_missing(self):
        self.reg.OpenKey.side_effect=FileNotFoundError
        self.assertFalse(startup.registration())
        self.assertFalse(startup.registration(False))
        self.reg.CreateKeyEx.assert_not_called()
        self.reg.SetValueEx.assert_not_called()
        self.reg.DeleteValue.assert_not_called()

    def test_sign_in_on_and_off(self):
        present=(self.expected,1)
        self.reg.QueryValueEx.side_effect=[FileNotFoundError,present,present,present,FileNotFoundError]
        self.assertTrue(startup.registration(True))
        self.reg.CreateKeyEx.assert_called_once_with(self.reg.HKEY_CURRENT_USER,startup.RUN,0,3)
        self.reg.SetValueEx.assert_called_once_with(self.reg.CreateKeyEx.return_value,
                                                    "BatchDrop",0,1,self.expected)
        self.assertTrue(startup.registration())
        self.assertFalse(startup.registration(False))
        self.reg.DeleteValue.assert_called_once_with(self.reg.OpenKey.return_value,"BatchDrop")

    def test_other_installation_is_preserved(self):
        self.reg.QueryValueEx.return_value=("another installation",1)
        for requested in (None,True,False):
            with self.assertRaises(startup.StartupError):
                startup.registration(requested)
        self.reg.DeleteValue.assert_not_called()
        self.reg.SetValueEx.assert_not_called()

    def test_access_denied(self):
        self.reg.CreateKeyEx.side_effect=PermissionError
        with self.assertRaises(startup.StartupError):
            startup.registration(True)


class LaunchTests(unittest.TestCase):
    def test_quoted_command(self):
        with patch.object(startup.sys,"executable","My Python/python.exe"),patch.object(startup.Path,"is_file",return_value=True):
            self.assertEqual(startup.command(),
                f'"{startup.Path("My Python/pythonw.exe")}" "{startup.Path(startup.__file__).resolve().with_name("BatchDrop.pyw")}" --start-in-tray')
