; NXElectrodeAI NSIS 安装脚本（onedir，用户级安装，不需要管理员权限）
; 编译：makensis /DVERSION=1.0.1 installer.nsi
; 前提：stage\NXElectrodeAI\ 已放好 onedir 产物（exe + _internal + 附带文件），
;       绝不把含 API Key 的 config.json 放进 stage。
Unicode True
!ifndef VERSION
  !define VERSION "1.0.1"
!endif

Name "NXElectrodeAI"
OutFile "NXElectrodeAI-v${VERSION}-Setup.exe"
InstallDir "$LOCALAPPDATA\Programs\NXElectrodeAI"
InstallDirRegKey HKCU "Software\NXElectrodeAI" "InstallDir"
RequestExecutionLevel user
SetCompressor /SOLID lzma
BrandingText "NXElectrodeAI v${VERSION}"

Page directory
Page instfiles
UninstPage uninstConfirm
UninstPage instfiles

Section "Install"
  SetOutPath "$INSTDIR"
  ; 已有 config.json（含 API Key）绝不覆盖：
  ; 先以 SetOverwrite off 放一份种子配置（stage 里没有就跳过，不报错），
  ; 再用 /x config.json 排除它安装其余全部文件。
  SetOverwrite off
  File /nonfatal "stage\NXElectrodeAI\config.json"
  SetOverwrite on
  File /r /x config.json "stage\NXElectrodeAI\*.*"

  WriteUninstaller "$INSTDIR\Uninstall.exe"
  ; 后台查新版：每天 10:00 + 每次登录检查，有新版弹窗，不用打开软件
  ExecWait 'schtasks /Create /F /TN "NXElectrodeAIUpdateCheck" /SC DAILY /ST 10:00 /TR "\"$INSTDIR\NXElectrodeAI.exe\" --check-update-bg"'
  ExecWait 'schtasks /Create /F /TN "NXElectrodeAIUpdateCheckLogon" /SC ONLOGON /TR "\"$INSTDIR\NXElectrodeAI.exe\" --check-update-bg"'
  WriteRegStr HKCU "Software\NXElectrodeAI" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\NXElectrodeAI" "DisplayName" "NXElectrodeAI"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\NXElectrodeAI" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\NXElectrodeAI" "Publisher" "NXElectrodeAI"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\NXElectrodeAI" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\NXElectrodeAI" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\NXElectrodeAI" "NoModify" 1
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\NXElectrodeAI" "NoRepair" 1

  CreateDirectory "$SMPROGRAMS\NXElectrodeAI"
  CreateShortcut "$SMPROGRAMS\NXElectrodeAI\NXElectrodeAI.lnk" "$INSTDIR\NXElectrodeAI.exe"
  CreateShortcut "$SMPROGRAMS\NXElectrodeAI\卸载 NXElectrodeAI.lnk" "$INSTDIR\Uninstall.exe"
  CreateShortcut "$DESKTOP\NXElectrodeAI.lnk" "$INSTDIR\NXElectrodeAI.exe"
SectionEnd

Section "Uninstall"
  ExecWait 'schtasks /Delete /F /TN "NXElectrodeAIUpdateCheck"'
  ExecWait 'schtasks /Delete /F /TN "NXElectrodeAIUpdateCheckLogon"'
  Delete "$DESKTOP\NXElectrodeAI.lnk"
  Delete "$SMPROGRAMS\NXElectrodeAI\NXElectrodeAI.lnk"
  Delete "$SMPROGRAMS\NXElectrodeAI\卸载 NXElectrodeAI.lnk"
  RMDir "$SMPROGRAMS\NXElectrodeAI"
  Delete "$INSTDIR\NXElectrodeAI.exe"
  RMDir /r "$INSTDIR\_internal"
  RMDir /r "$INSTDIR\skill"
  RMDir /r "$INSTDIR\nx12"
  Delete "$INSTDIR\config.example.json"
  Delete "$INSTDIR\README.md"
  Delete "$INSTDIR\install_to_nx12.bat"
  Delete "$INSTDIR\Uninstall.exe"
  ; config.json（含 API Key）保留，RMDir 在目录非空时会失败，正好留住它
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\NXElectrodeAI"
  DeleteRegKey HKCU "Software\NXElectrodeAI"
SectionEnd
