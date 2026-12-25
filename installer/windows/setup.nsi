Unicode true
RequestExecutionLevel user
!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "FileFunc.nsh"
!include "StrFunc.nsh"
!include "Win\WinError.nsh"
!include "Win\WinNT.nsh"
${StrLoc}
!define PRODUCT "Astra Take Me Away"
!define REG "Software\Microsoft\Windows\CurrentVersion\Uninstall\${ID}"
!define RUN "Software\Microsoft\Windows\CurrentVersion\Run"
Name "${PRODUCT} ${VERSION}"
OutFile "${OUTPUT}"
; 末尾的反斜杠让“浏览”直接采用选中的目录，不再追加产品名。
InstallDir "$LOCALAPPDATA\Programs\${ID}\"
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
!define MUI_DIRECTORYPAGE_VERIFYONLEAVE
!define MUI_PAGE_CUSTOMFUNCTION_LEAVE Validate
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_TEXT "$(FinishText)"
!define MUI_FINISHPAGE_TEXT_LARGE
!define MUI_FINISHPAGE_RUN "$INSTDIR\app\AstraHUD.exe"
!define MUI_FINISHPAGE_RUN_TEXT "$(LaunchText)"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"
!insertmacro MUI_LANGUAGE "SimpChinese"

LangString FinishText ${LANG_ENGLISH} "Setup is complete. If automatic probes are enabled, one batch runs when the effort level is known after installation or update. A new installation checks the first turn of each day and chat, then 20% of other turns. Each batch uses quota or API credits for 3 to 6 requests. Disable in Fingerprints > Probe settings. Saved preferences are kept."
LangString FinishText ${LANG_SIMPCHINESE} "安装完成。自动抽检开启时，每次安装或更新后，读到对话档位即抽检一批。默认抽检每日首轮（含续聊）和新对话首轮，其余轮次概率 20%。同轮只抽一批。每批并发请求 3 次，被拒的组换语言补测一次，最多 6 次，消耗额度或自定义线路 API 费用。可在「模型指纹 → 指纹配置」中关闭。已有设置会保留。"
LangString LaunchText ${LANG_ENGLISH} "Open Astra and configure settings"
LangString LaunchText ${LANG_SIMPCHINESE} "打开应用并进行基础设置"
LangString InvalidRecord ${LANG_ENGLISH} "The previous installation does not match its records. Check the install folder."
LangString InvalidRecord ${LANG_SIMPCHINESE} "旧安装记录与程序不符，请先检查安装目录。"
LangString EmptyFolder ${LANG_ENGLISH} "The selected folder is not empty. Choose an empty folder separate from your personal data."
LangString EmptyFolder ${LANG_SIMPCHINESE} "目标目录不为空，请选择空的程序目录，避免与个人资料混用。"
LangString ProtectedFolder ${LANG_ENGLISH} "This folder is reserved for personal data. Choose another location."
LangString ProtectedFolder ${LANG_SIMPCHINESE} "目标目录属于受保护的个人资料目录，请选择其他位置。"
LangString InvalidPath ${LANG_ENGLISH} "The path is invalid. Enter the full path to a folder."
LangString InvalidPath ${LANG_SIMPCHINESE} "目标路径无效，请输入完整的文件夹路径。"
LangString FolderAccess ${LANG_ENGLISH} "Setup cannot access this folder. Check your read and write permissions or choose another location."
LangString FolderAccess ${LANG_SIMPCHINESE} "无法访问目标目录，请检查读写权限或选择其他位置。"
LangString DiskSpace ${LANG_ENGLISH} "There is not enough free space on the selected drive."
LangString DiskSpace ${LANG_SIMPCHINESE} "目标磁盘的可用空间不足。"
LangString OldSubfolder ${LANG_ENGLISH} "You cannot install Astra in a subfolder of the previous installation. Choose another location."
LangString OldSubfolder ${LANG_SIMPCHINESE} "不能安装到旧程序的子目录，请选择其他位置。"
LangString Migrate ${LANG_ENGLISH} "Move to $INSTDIR and remove the old program from $Old? Your data will be kept."
LangString Migrate ${LANG_SIMPCHINESE} "迁移至 $INSTDIR 并移除 $Old 中的旧程序？个人资料将保留。"
LangString InstallFail ${LANG_ENGLISH} "Setup could not finish. Check for active probes, free disk space and folder access, then try again."
LangString InstallFail ${LANG_SIMPCHINESE} "安装未完成。请检查抽测状态、目录和磁盘空间，再运行安装包。"
LangString RemoveFail ${LANG_ENGLISH} "Could not remove Astra safely. Finish any probes and close apps using its files, then retry."
LangString RemoveFail ${LANG_SIMPCHINESE} "无法安全移除程序。请先结束抽测并关闭占用文件的程序，再重试。"

Function .onInit
  System::Call 'kernel32::CreateMutexW(p 0,i 0,w "Local\${ID}-Setup") p.r0 ?e'
  Pop $1
  ${If} $1 != 0
    SetErrorLevel 2
    Abort
  ${EndIf}
  ReadRegStr $Old HKCU "${REG}" "InstallLocation"
  ${GetParameters} $Params
  !ifdef TEST
    ; 在同一台机器上验收两种向导语言，不更改 Windows 的显示语言。
    ${GetOptions} $Params "/LANG=" $0
    ${If} $0 == ${LANG_ENGLISH}
    ${OrIf} $0 == ${LANG_SIMPCHINESE}
      StrCpy $LANGUAGE $0
    ${EndIf}
  !endif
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

Function NormalizeInstallDir
  ; NSIS 会先从 $INSTDIR 删除非法字符（包括带引号路径的盘符冒号）。
  ; 读取编辑框原文，先处理资源管理器“复制为路径”的外层引号。
  ${If} ${Silent}
    StrCpy $0 $INSTDIR
  ${Else}
    System::Call 'user32::GetWindowTextW(p $mui.DirectoryPage.Directory, w .r0, i ${NSIS_MAX_STRLEN})'
    System::Call 'shlwapi::StrTrimW(w r0 r0, w " $\t")'
    System::Call 'shlwapi::PathUnquoteSpacesW(w r0 r0)'
  ${EndIf}
  StrCpy $1 $0 2 1
  StrCpy $2 $0 2
  ${If} $1 != ":\"
  ${AndIf} $2 != "\\"
    Goto invalid
  ${EndIf}
  ; GetFullPathNameW 会悄悄去掉目录名的尾点。先检查各段，保留 . 和 .. 的语义。
  StrCpy $1 $0
  ${DoWhile} $1 != ""
    ${GetFileName} "$1" $2
    StrCpy $3 $2 1 -1
    ${If} $3 == " "
      Goto invalid
    ${ElseIf} $3 == "."
    ${AndIf} $2 != "."
    ${AndIf} $2 != ".."
      Goto invalid
    ${EndIf}
    ${GetParent} "$1" $1
  ${Loop}
  System::Call 'kernel32::GetFullPathNameW(w r0, i ${NSIS_MAX_STRLEN}, w .r0, p 0) i.r1'
  ${If} $1 == 0
  ${OrIf} $1 >= 260
    Goto invalid
  ${EndIf}
  System::Call 'shlwapi::PathRemoveBackslashW(w r0 r0)'
  StrCpy $1 $0 4
  StrCpy $INSTDIR $0
  ; 拒绝设备路径和会被 NSIS 改写的路径。
  ${If} $1 == "\\.\"
  ${OrIf} $1 == "\\?\"
  ${OrIf} $INSTDIR S!= $0
    Goto invalid
  ${EndIf}
  ${IfNot} ${Silent}
    System::Call 'user32::SetWindowTextW(p $mui.DirectoryPage.Directory, w r0)'
  ${EndIf}
  ClearErrors
  Return
  invalid:
    SetErrors
FunctionEnd

; $0 = 0 空，1 非空，-1 枚举失败。区分枚举结束与中途失败。
Function CheckDirectoryContents
  StrCpy $0 -1
  ; WIN32_FIND_DATAW 共 592 字节，cFileName 的偏移量为 44。
  System::Alloc 592
  Pop $1
  StrCmp $1 0 done
  System::Call 'kernel32::FindFirstFileW(w "$INSTDIR\*", p r1) p.r2 ?e'
  Pop $3
  ${If} $2 == -1
    ; 部分文件系统的空目录没有 . 和 .. 条目。
    ${If} $3 == ${ERROR_FILE_NOT_FOUND}
      StrCpy $0 0
    ${EndIf}
  ${Else}
    IntOp $4 $1 + 44
    ${Do}
      System::Call '*$4(&w260 .r5)'
      ${If} $5 S!= "."
      ${AndIf} $5 S!= ".."
        StrCpy $0 1
        ${ExitDo}
      ${EndIf}
      System::Call 'kernel32::FindNextFileW(p r2, p r1) i.r5 ?e'
      Pop $3
      ${If} $5 == 0
        ${If} $3 == ${ERROR_NO_MORE_FILES}
          StrCpy $0 0
        ${EndIf}
        ${ExitDo}
      ${EndIf}
    ${Loop}
    System::Call 'kernel32::FindClose(p r2)'
  ${EndIf}
  System::Free $1
  done:
FunctionEnd

Function Validate
  Call NormalizeInstallDir
  IfErrors invalid
  ${If} $Old != ""
    ReadINIStr $1 "$Old\astra.ini" "install" "id"
    ${If} $1 != "${ID}"
    ${OrIfNot} ${FileExists} "$Old\Uninstall.exe"
    ${OrIfNot} ${FileExists} "$Old\app\AstraHUD.exe"
      MessageBox MB_ICONSTOP "$(InvalidRecord)" /SD IDOK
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
      MessageBox MB_ICONSTOP "$(ProtectedFolder)" /SD IDOK
      SetErrorLevel 5
      Abort
    ${EndIf}
    ; 逐级检查到已存在的目录。仅文件或路径不存在时才允许新建。
    StrCpy $0 $INSTDIR
    ${Do}
      System::Call 'kernel32::GetFileAttributesW(w r0) i.r1 ?e'
      Pop $2
      ${If} $1 != -1
        IntOp $1 $1 & ${FILE_ATTRIBUTE_DIRECTORY}
        StrCmp $1 0 invalid
        ${ExitDo}
      ${EndIf}
      ${If} $2 == ${ERROR_FILE_NOT_FOUND}
      ${OrIf} $2 == ${ERROR_PATH_NOT_FOUND}
        System::Call 'shlwapi::PathRemoveFileSpecW(w r0 r0) i.r1'
        StrCmp $1 0 invalid
      ${ElseIf} $2 == ${ERROR_INVALID_NAME}
      ${OrIf} $2 == ${ERROR_INVALID_DRIVE}
        Goto invalid
      ${Else}
        Goto inaccessible
      ${EndIf}
    ${Loop}
    ; OPEN_EXISTING + FILE_FLAG_BACKUP_SEMANTICS，仅核对权限，不写试探文件。
    StrCpy $1 4 ; FILE_ADD_SUBDIRECTORY
    ${If} $0 == $INSTDIR
      StrCpy $1 7 ; 另需 FILE_LIST_DIRECTORY 和 FILE_ADD_FILE
    ${EndIf}
    System::Call 'kernel32::CreateFileW(w r0, i r1, i 7, p 0, i 3, i 0x02000000, p 0) p.r2'
    StrCmp $2 -1 inaccessible
    System::Call 'kernel32::CloseHandle(p r2)'
    ${If} $0 == $INSTDIR
      Call CheckDirectoryContents
      StrCmp $0 -1 inaccessible
      ${If} $0 == 1
        MessageBox MB_ICONSTOP "$(EmptyFolder)" /SD IDOK
        SetErrorLevel 5
        Abort
      ${EndIf}
    ${EndIf}
    ${If} $Old != ""
      ${StrLoc} $1 "$INSTDIR\" "$Old\" ">"
      ${If} $1 == 0
        MessageBox MB_ICONSTOP "$(OldSubfolder)" /SD IDOK
        SetErrorLevel 6
        Abort
      ${EndIf}
      MessageBox MB_YESNO|MB_ICONQUESTION "$(Migrate)" /SD IDNO IDYES +3
      SetErrorLevel 7
      Abort
    ${EndIf}
  ${EndIf}
  ; “离开页面时验证”仍须检查 NSIS 对规范化路径的判定和磁盘空间。
  ${IfNot} ${Silent}
    GetInstDirError $1
    ${If} $1 == 2
      MessageBox MB_ICONSTOP "$(DiskSpace)"
      SetErrorLevel 8
      Abort
    ${ElseIf} $1 != 0
      Goto invalid
    ${EndIf}
  ${EndIf}
  SetErrorLevel 0
  Return
  invalid:
    MessageBox MB_ICONSTOP "$(InvalidPath)" /SD IDOK
    SetErrorLevel 10
    Abort
  inaccessible:
    MessageBox MB_ICONSTOP "$(FolderAccess)" /SD IDOK
    SetErrorLevel 11
    Abort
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
      !ifdef TEST
        ; 测试包的启动快捷方式位于程序目录内，迁移后不能让它占用旧目录。
        Delete "$Old\Startup.lnk"
      !endif
      RMDir "$Old"
    ${EndIf}
  ${EndIf}
  ; 刚解压的文件可能暂时被占用。最多等待 5 秒，不替换已存在的 app。
  StrCpy $2 20
  ${Do}
    System::Call 'kernel32::MoveFileW(w "$INSTDIR\.incoming", w "$INSTDIR\app") i.r0 ?e'
    Pop $1
    ${If} $0 != 0
      ${ExitDo}
    ${EndIf}
    ${If} $1 != ${ERROR_ACCESS_DENIED}
    ${AndIf} $1 != ${ERROR_SHARING_VIOLATION}
      Goto clearstage
    ${EndIf}
    StrCmp $2 0 clearstage
    Sleep 250
    IntOp $2 $2 - 1
  ${Loop}
  ClearErrors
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
    MessageBox MB_ICONSTOP "$(InstallFail)" /SD IDOK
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
    MessageBox MB_ICONSTOP "$(RemoveFail)" /SD IDOK
    SetErrorLevel 9
    Abort
  done:
SectionEnd
