Unicode true
RequestExecutionLevel user
!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "FileFunc.nsh"
!include "StrFunc.nsh"
${StrLoc}
!define PRODUCT "Astra Take Me Away"
!define REG "Software\Microsoft\Windows\CurrentVersion\Uninstall\${ID}"
!define RUN "Software\Microsoft\Windows\CurrentVersion\Run"
Name "${PRODUCT} ${VERSION}"
OutFile "${OUTPUT}"
InstallDir "$LOCALAPPDATA\Programs\${ID}"
InstallDirRegKey HKCU "${REG}" "InstallLocation"
Icon "${WORK}\astra.ico"
UninstallIcon "${WORK}\astra.ico"
VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "${PRODUCT}"
VIAddVersionKey "FileDescription" "${PRODUCT} Setup"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "Astra Take Me Away contributors"
SetCompressor zlib
SetDatablockOptimize off
ShowInstDetails nevershow
Var Old
Var Params
Var Updating
Var Replacing

!define MUI_ABORTWARNING
!define MUI_PAGE_CUSTOMFUNCTION_LEAVE Validate
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_TEXT "安装完成。自动抽检开启时，每次安装或更新后，读到对话档位即抽检一批。默认抽检每日首轮（含续聊）和新对话首轮，其余轮次概率 20%。同轮只抽一批。每批并发请求 3 次，被拒的组换语言补测一次，最多 6 次，消耗额度或自定义线路 API 费用。可在「模型指纹 → 自动抽检」中关闭。已有设置会保留。"
!define MUI_FINISHPAGE_RUN "$INSTDIR\app\AstraHUD.exe"
!define MUI_FINISHPAGE_RUN_TEXT "打开应用并进行基础设置"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

Function .onInit
  System::Call 'kernel32::CreateMutexW(p 0,i 0,w "Local\${ID}-Setup") p.r0 ?e'
  Pop $1
  ${If} $1 != 0
    SetErrorLevel 2
    Abort
  ${EndIf}
  ReadRegStr $Old HKCU "${REG}" "InstallLocation"
  ${GetParameters} $Params
  ${GetOptions} $Params "/UPDATE" $0
  ${IfNot} ${Errors}
    StrCpy $Updating 1
    ${If} $Old == ""
      SetErrorLevel 3
      Abort
    ${EndIf}
    StrCpy $INSTDIR $Old
  ${EndIf}
FunctionEnd

Function Validate
  System::Call 'kernel32::GetFullPathNameW(w "$INSTDIR", i ${NSIS_MAX_STRLEN}, w .r0, p 0) i.r1'
  ${If} $1 == 0
  ${OrIf} $1 >= ${NSIS_MAX_STRLEN}
  ${OrIf} $0 == ""
    SetErrorLevel 10
    Abort
  ${EndIf}
  StrCpy $INSTDIR $0
  ${If} $Old != ""
    ReadINIStr $1 "$Old\astra.ini" "install" "id"
    ${If} $1 != "${ID}"
    ${OrIfNot} ${FileExists} "$Old\Uninstall.exe"
    ${OrIfNot} ${FileExists} "$Old\app\AstraHUD.exe"
      MessageBox MB_ICONSTOP "旧安装记录与程序不符，请先检查安装目录。" /SD IDOK
      SetErrorLevel 4
      Abort
    ${EndIf}
  ${EndIf}
  ${If} $INSTDIR != $Old
    ${StrLoc} $1 "$INSTDIR\" "$LOCALAPPDATA\${ID}\" ">"
    ${StrLoc} $2 "$INSTDIR\" "$LOCALAPPDATA\CodexUsagePixelMeter\" ">"
    ${StrLoc} $3 "$INSTDIR\" "$PROFILE\.codex\" ">"
    ${If} $1 == 0
    ${OrIf} $2 == 0
    ${OrIf} $3 == 0
    ${OrIf} ${FileExists} "$INSTDIR\*.*"
      MessageBox MB_ICONSTOP "请选择空的程序目录，避免与个人资料混用。" /SD IDOK
      SetErrorLevel 5
      Abort
    ${EndIf}
    ${If} $Old != ""
      ${StrLoc} $1 "$INSTDIR\" "$Old\" ">"
      ${If} $1 == 0
        SetErrorLevel 6
        Abort
      ${EndIf}
      MessageBox MB_YESNO|MB_ICONQUESTION "迁移至 $INSTDIR 并移除 $Old 中的旧程序？个人资料将保留。" /SD IDNO IDYES +3
      SetErrorLevel 7
      Abort
    ${EndIf}
  ${EndIf}
  SetErrorLevel 0
FunctionEnd

Section
  IfSilent 0 +2
    Call Validate
  IfFileExists "$INSTDIR\.incoming\*.*" failed
  ClearErrors
  SetOutPath "$INSTDIR\.incoming"
  SetOverwrite on
  File /r "${WORK}\dist\AstraHUD\*.*"
  IfErrors clearstage
  SetOutPath "$INSTDIR"
  ${If} $Old != ""
    ClearErrors
    ExecWait '"$Old\Uninstall.exe" /S /REPLACE _?=$Old' $1
    ${If} ${Errors}
    ${OrIf} $1 != 0
      Goto clearstage
    ${EndIf}
    ${If} $Old != $INSTDIR
      Delete "$Old\Uninstall.exe"
      IfErrors clearstage
      Delete "$Old\astra.ini"
      RMDir "$Old"
    ${EndIf}
  ${EndIf}
  ClearErrors
  Rename "$INSTDIR\.incoming" "$INSTDIR\app"
  IfErrors failed
  WriteINIStr "$INSTDIR\astra.ini" "install" "id" "${ID}"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "${REG}" "DisplayName" "${ID}"
  WriteRegStr HKCU "${REG}" "Publisher" "zhaotingding"
  WriteRegStr HKCU "${REG}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${REG}" "DisplayIcon" "$INSTDIR\app\AstraHUD.exe"
  WriteRegStr HKCU "${REG}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${REG}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegDWORD HKCU "${REG}" "NoModify" 1
  WriteRegDWORD HKCU "${REG}" "NoRepair" 1
  ; 单一登录入口，避免 MSIX 宿主下的 Run 注册表重定向。测试包只在隔离目录验证。
  !ifdef TEST
    CreateShortcut "$INSTDIR\Startup.lnk" "$INSTDIR\app\AstraHUD.exe" "--startup"
  !else
    CreateDirectory "$SMSTARTUP"
    CreateShortcut "$SMSTARTUP\${ID}.lnk" "$INSTDIR\app\AstraHUD.exe" "--startup"
    IfErrors failed
    DeleteRegValue HKCU "${RUN}" "${ID}"
    ClearErrors
  !endif
  CreateShortcut "$SMPROGRAMS\${ID}.lnk" "$INSTDIR\app\AstraHUD.exe"
  CreateShortcut "$DESKTOP\${ID}.lnk" "$INSTDIR\app\AstraHUD.exe"
  IfErrors failed
  ; One pending batch per completed installation, including a same-version reinstall.
  ${If} $Old == ""
    WriteRegStr HKCU "${REG}" "PendingProbe" "install"
  ${Else}
    WriteRegStr HKCU "${REG}" "PendingProbe" "update"
  ${EndIf}
  ${If} $Updating == 1
    Exec '"$INSTDIR\app\AstraHUD.exe" --startup'
    IfErrors failed
  ${EndIf}
  SetErrorLevel 0
  Goto done
  clearstage:
    StrCpy $0 "$INSTDIR\.incoming"
    !include "${WORK}\files.nsh"
    RMDir "$0"
  failed:
    MessageBox MB_ICONSTOP "安装未完成。请检查抽测状态、目录和磁盘空间，再运行安装包。" /SD IDOK
    SetErrorLevel 8
    Abort
  done:
SectionEnd

Section "Uninstall"
  ReadRegStr $1 HKCU "${REG}" "InstallLocation"
  ReadINIStr $2 "$INSTDIR\astra.ini" "install" "id"
  ${If} $1 != $INSTDIR
  ${OrIf} $2 != "${ID}"
    Goto blocked
  ${EndIf}
  ${GetParameters} $Params
  ${GetOptions} $Params "/REPLACE" $0
  ${IfNot} ${Errors}
    StrCpy $Replacing 1
  ${EndIf}
  ClearErrors
  ExecWait '"$INSTDIR\app\AstraHUD.exe" --shutdown' $1
  IfErrors blocked
  StrCmp $1 0 +2
    Goto blocked
  ${If} $Replacing != 1
    ExecWait '"$INSTDIR\app\AstraHUD.exe" --restore' $1
    IfErrors blocked
    StrCmp $1 0 +2
      Goto blocked
  ${EndIf}
  StrCpy $0 "$INSTDIR\app"
  ClearErrors
  Delete "$0\AstraHUD.exe"
  IfErrors blocked
  !include "${WORK}\files.nsh"
  RMDir "$0"
  IfFileExists "$0\*.*" blocked
  ${If} $Replacing != 1
    DeleteRegKey HKCU "${REG}"
    DeleteRegValue HKCU "${RUN}" "${ID}"
    !ifdef TEST
      Delete "$INSTDIR\Startup.lnk"
    !else
      Delete "$SMSTARTUP\${ID}.lnk"
    !endif
    Delete "$SMPROGRAMS\${ID}.lnk"
    Delete "$DESKTOP\${ID}.lnk"
    Delete "$INSTDIR\astra.ini"
    Delete "$INSTDIR\Uninstall.exe"
    RMDir "$INSTDIR"
  ${EndIf}
  SetErrorLevel 0
  Goto done
  blocked:
    MessageBox MB_ICONSTOP "无法安全移除程序。请先结束抽测并关闭占用文件的程序，再重试。" /SD IDOK
    SetErrorLevel 9
    Abort
  done:
SectionEnd
