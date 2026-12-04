import sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path('ryujin-panel').resolve()))
import panel
class LCDTests(unittest.TestCase):
 def test_modes_and_persistence(self):
  with tempfile.TemporaryDirectory() as d, patch.object(panel,'PROFILE',Path(d)/'profile.json'), patch.object(panel,'open_hid',return_value=42), patch.object(panel.os,'close'), patch.object(panel,'hid_command') as command:
   for mode in ('off','clock','text',0,1,2):
    panel.set_lcd(mode)
    self.assertEqual(panel.LCD_STATE['mode'],mode)
    self.assertEqual(panel.json.loads(panel.PROFILE.read_text())['mode'],mode)
   self.assertTrue(all(len(c.args[1])<=65 for c in command.call_args_list))
   self.assertTrue(all(c.args[1][1] in (0x51,0x52,0x53,0x5c,0x5d) for c in command.call_args_list))
 def test_lcd_off_and_on(self):
  with tempfile.TemporaryDirectory() as d, patch.object(panel,'PROFILE',Path(d)/'profile.json'), patch.object(panel,'open_hid',return_value=42), patch.object(panel.os,'close'), patch.object(panel,'hid_command') as command:
   panel.set_lcd('off')
   self.assertEqual(command.call_count,1)
   packet=command.call_args.args[1]
   self.assertEqual((packet[1],packet[6],packet[8],packet[12],packet[13]),(0x5c,1,0,0,0))
   command.reset_mock()
   panel.set_lcd('clock')
   self.assertEqual(command.call_args_list[0].args[1][6],0)
 def test_aura_all_channels_off(self):
  response=bytearray(65);response[4+2]=3;response[4+0x1b]=8;response[4+0x1d]=1
  with patch.object(panel,'open_hid',return_value=42), patch.object(panel.os,'close'), patch.object(panel,'hid_command',return_value=response), patch.object(panel,'send_report') as send:
   panel.set_aura('off')
   self.assertEqual([c.args[1] for c in send.call_args_list],[(0xec,0x35,c,0,0,0) for c in range(4)])
 def test_failure_does_not_save(self):
  with tempfile.TemporaryDirectory() as d, patch.object(panel,'PROFILE',Path(d)/'profile.json'), patch.object(panel,'open_hid',return_value=42), patch.object(panel.os,'close'), patch.object(panel,'hid_command',side_effect=OSError('timeout')):
   with self.assertRaises(OSError): panel.set_lcd('clock')
   self.assertFalse(panel.PROFILE.exists())
 def test_reject_oversized_report(self):
  with self.assertRaises(ValueError): panel.send_report(0,b'x'*66)
 def test_stale_sensor_data(self):
  panel.HISTORY.clear()
  with self.assertRaises(OSError): panel.send_lcd_readings(0)
if __name__ == '__main__':
 unittest.main()
