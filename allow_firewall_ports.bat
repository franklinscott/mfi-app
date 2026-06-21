@echo off
echo This script opens Windows Firewall for Bliss One and LendMe app ports.
echo Run as Administrator.
netsh advfirewall firewall add rule name="MFI Bliss One 5010" dir=in action=allow protocol=TCP localport=5010
netsh advfirewall firewall add rule name="MFI LendMe 5020" dir=in action=allow protocol=TCP localport=5020
echo Done.
pause
