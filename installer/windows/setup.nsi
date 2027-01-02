Unicode true
RequestExecutionLevel user
!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "FileFunc.nsh"
!include "StrFunc.nsh"
!include "Win\WinError.nsh"
!include "Win\WinNT.nsh"
; 部分 NSIS 3 版本的 WinError.nsh 未定义此 Windows 错误码。
!ifndef ERROR_INVALID_NAME
  !define ERROR_INVALID_NAME 123
!endif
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
VIProductVersion "${WINVERSION}"
VIAddVersionKey "ProductName" "${PRODUCT}"
VIAddVersionKey "FileDescription" "${PRODUCT} Setup"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "Astra Take Me Away contributors"
SetCompressor /SOLID lzma
SetDatablockOptimize off
ShowInstDetails nevershow
Var Old
Var Params
Var Updating
Var Replacing
Var Result
Var Failure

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

!ifdef DELTA_FROM
LangString DeltaBase ${LANG_ENGLISH} "This update requires an intact installation of one of these versions in its original folder: ${DELTA_FROM}."
LangString DeltaBase ${LANG_SIMPCHINESE} "请先确认原目录内已安装以下版本之一且文件完整。${DELTA_FROM}"
!endif

LangString FinishText ${LANG_ENGLISH} "Setup complete. Astra checks after install or update, on the first turn each day and chat, and on 20% of other turns by default. Dubias uses 3–6 calls. An uncertain result or mismatch adds 3–6 ModelBank calls including retries. Quota or API charges apply. Disable in Fingerprints > Probe settings. Saved choices are kept."
LangString FinishText ${LANG_SIMPCHINESE} "安装完成。默认在安装或更新后、每日和新对话首轮抽检，其余轮次概率 20%。Dubias 每批 3 至 6 次请求，存疑或不一致时 ModelBank 复核含重试再发 3 至 6 次，消耗额度或 API 费用。在「模型指纹 → 指纹配置」可关闭。保留原有设置。"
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
LangString Recovering ${LANG_ENGLISH} "An unfinished installation was detected. Setup will check it and recover the previous installation if necessary."
LangString Recovering ${LANG_SIMPCHINESE} "检测到上次安装未完成，安装器将检查进度，必要时恢复原版本。"
LangString RecoveryFailed ${LANG_ENGLISH} "Setup cannot safely recover the installation. Existing files and recovery data were kept. Close applications using these files, check permissions and run setup again."
LangString RecoveryFailed ${LANG_SIMPCHINESE} "暂时无法安全恢复安装。已保留现有文件和恢复记录。请解除占用、检查权限后重新运行安装器。"
LangString ReservedPath ${LANG_ENGLISH} "Setup cannot verify the staging or backup location. Check folder contents and permissions. No existing installation was removed."
LangString ReservedPath ${LANG_SIMPCHINESE} "无法确认暂存或备份位置，请检查目录内容和权限。未移除已有安装。"
LangString StopFailed ${LANG_ENGLISH} "Could not stop the previous version. Update cancelled. Close Astra and try again."
LangString StopFailed ${LANG_SIMPCHINESE} "无法停止旧版本，升级已取消。请关闭程序后重试。"
LangString BackupFailed ${LANG_ENGLISH} "Could not back up the previous version. The original installation is intact. Close applications using it and try again."
LangString BackupFailed ${LANG_SIMPCHINESE} "无法备份旧版本，原安装已保留。请解除文件占用后重试。"
LangString Restored ${LANG_ENGLISH} "Update failed. The previous version has been restored. Check file access and permissions, then try again."
LangString Restored ${LANG_SIMPCHINESE} "升级失败，已恢复原版本。请检查文件占用及权限后重试。"
LangString InUse ${LANG_ENGLISH} "Application files could not be switched. The previous installation was preserved. Close applications using these files and run setup again."
LangString InUse ${LANG_SIMPCHINESE} "程序文件被占用或无法切换，已保留原安装。请解除占用并重新运行安装器。"
LangString MigrationFailed ${LANG_ENGLISH} "Migration failed. The previous installation and personal data have been preserved. Check folder access and try again."
LangString MigrationFailed ${LANG_SIMPCHINESE} "迁移失败，已保留原安装位置和个人资料。请检查目录占用与权限后重试。"
LangString Retained ${LANG_ENGLISH} "Installation succeeded. Earlier files without a matching inventory were kept under .astra-preserved-* at the old location."
LangString Retained ${LANG_SIMPCHINESE} "安装已成功。未能用清单确认的旧文件保留在原位置的 .astra-preserved-* 目录中。"
LangString CleanupPending ${LANG_ENGLISH} "Installation succeeded. Cleanup is pending. Close applications using the previous files and run setup again to finish cleanup."
LangString CleanupPending ${LANG_SIMPCHINESE} "安装已成功，旧版备份暂时无法清理。请解除占用后重新运行安装器完成清理。"
LangString NotRemoved ${LANG_ENGLISH} "Files outside the installation inventory have been kept in the application folder."
LangString NotRemoved ${LANG_SIMPCHINESE} "已在程序目录内保留安装清单之外的文件。"

!macro Worker command
  ClearErrors
  ExecWait '"$PLUGINSDIR\AstraSetup.exe" ${command}' $Result
  IfErrors 0 +2
    StrCpy $Result 4
!macroend

; 即便旧客户端已退出，也保留一次安装结果。只记目标版本和退出码。
!macro SetupResult code
  ReadEnvStr $R8 "LOCALAPPDATA"
  StrCpy $R8 "$R8\${ID}"
  CreateDirectory "$R8"
  WriteINIStr "$R8\last-install.ini" "setup" "version" "${VERSION}"
  WriteINIStr "$R8\last-install.ini" "setup" "code" "${code}"
  SetErrorLevel ${code}
!macroend

Function .onInit
  System::Call 'kernel32::CreateMutexW(p 0,i 0,w "Local\${ID}-Setup") p.r0 ?e'
  Pop $1
  ${If} $1 != 0
    !insertmacro SetupResult 2
    Abort
  ${EndIf}
  ${GetParameters} $Params
  !ifdef TEST
    ; 在同一台机器上验收两种向导语言，不更改 Windows 的显示语言。
    ${GetOptions} $Params "/LANG=" $0
    ${If} $0 == ${LANG_ENGLISH}
    ${OrIf} $0 == ${LANG_SIMPCHINESE}
      StrCpy $LANGUAGE $0
    ${EndIf}
  !endif
  ; 在读取旧安装记录之前恢复，包括 app 暂时不存在的中断窗口。
  InitPluginsDir
  SetOutPath "$PLUGINSDIR"
  File "${WORK}\AstraSetup.exe"
  IfFileExists "$LOCALAPPDATA\${ID}.setup-state" 0 +2
    MessageBox MB_ICONINFORMATION "$(Recovering)" /SD IDOK
  !insertmacro Worker "recover"
  ${If} $Result == 2
    MessageBox MB_ICONEXCLAMATION "$(Retained)" /SD IDOK
  ${ElseIf} $Result == 5
    MessageBox MB_ICONEXCLAMATION "$(CleanupPending)" /SD IDOK
    !insertmacro SetupResult 8
    Abort
  ${ElseIf} $Result != 0
  ${AndIf} $Result != 1
    MessageBox MB_ICONSTOP "$(RecoveryFailed)" /SD IDOK
    !insertmacro SetupResult 8
    Abort
  ${EndIf}
  ReadRegStr $Old HKCU "${REG}" "InstallLocation"
  ReadRegStr $1 HKCU "${REG}" "DisplayVersion"
  ${GetOptions} $Params "/UPDATE" $0
  ${IfNot} ${Errors}
    StrCpy $Updating 1
  ${EndIf}
  ; 应用内更新优先从在运行的旧客户端定位，手动覆盖仅检查选定目录。
  ${If} $Old == ""
  ${OrIf} $1 == ""
    ${If} $Updating == 1
    ${OrIf} ${FileExists} "$INSTDIR\app\.astra-files"
      !insertmacro Worker 'repair "$INSTDIR" "$Updating"'
      ${If} $Result != 0
        MessageBox MB_ICONSTOP "$(InvalidRecord)" /SD IDOK
        !insertmacro SetupResult 3
        Abort
      ${EndIf}
      ReadRegStr $Old HKCU "${REG}" "InstallLocation"
      ReadRegStr $1 HKCU "${REG}" "DisplayVersion"
    ${EndIf}
  ${EndIf}
  !ifdef DELTA_FROM
    ; 先核对实际安装版本。登记过期时由助手校验受保护清单后修复。
    !insertmacro Worker 'check-delta "${DELTA_FROM}"'
    ${If} $Old == ""
    ${OrIf} $Result != 0
      MessageBox MB_ICONSTOP "$(DeltaBase)" /SD IDOK
      !insertmacro SetupResult 31
      Abort
    ${EndIf}
    StrCpy $INSTDIR $Old
  !endif
  ${If} $Result != 0
  ${AndIf} $Old != ""
  ${AndIfNot} ${Silent}
    StrCpy $INSTDIR $Old
  ${EndIf}
  ${If} $Updating == 1
    ${If} $Old == ""
      !insertmacro SetupResult 3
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
  !ifdef DELTA_FROM
    ${If} $INSTDIR != $Old
      MessageBox MB_ICONSTOP "$(DeltaBase)" /SD IDOK
      SetErrorLevel 31
      Abort
    ${EndIf}
  !endif
  ${If} $Old != ""
    ReadINIStr $1 "$Old\astra.ini" "install" "id"
    ${If} $1 != "${ID}"
    ${OrIfNot} ${FileExists} "$Old\Uninstall.exe"
    ${OrIfNot} ${FileExists} "$Old\app\AstraHUD.exe"
      MessageBox MB_ICONSTOP "$(InvalidRecord)" /SD IDOK
      !insertmacro SetupResult 4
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
      !insertmacro SetupResult 5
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
        !insertmacro SetupResult 5
        Abort
      ${EndIf}
    ${EndIf}
    ${If} $Old != ""
      ${StrLoc} $1 "$INSTDIR\" "$Old\" ">"
      ${If} $1 == 0
        MessageBox MB_ICONSTOP "$(OldSubfolder)" /SD IDOK
        !insertmacro SetupResult 6
        Abort
      ${EndIf}
      MessageBox MB_YESNO|MB_ICONQUESTION "$(Migrate)" /SD IDNO IDYES migration_confirmed
      !insertmacro SetupResult 7
      Abort
      migration_confirmed:
    ${EndIf}
  ${EndIf}
  ; “离开页面时验证”仍须检查 NSIS 对规范化路径的判定和磁盘空间。
  ${IfNot} ${Silent}
    GetInstDirError $1
    ${If} $1 == 2
      MessageBox MB_ICONSTOP "$(DiskSpace)"
      !insertmacro SetupResult 8
      Abort
    ${ElseIf} $1 != 0
      Goto invalid
    ${EndIf}
  ${EndIf}
  SetErrorLevel 0
  Return
  invalid:
    MessageBox MB_ICONSTOP "$(InvalidPath)" /SD IDOK
    !insertmacro SetupResult 10
    Abort
  inaccessible:
    MessageBox MB_ICONSTOP "$(FolderAccess)" /SD IDOK
    !insertmacro SetupResult 11
    Abort
FunctionEnd

Section
  IfSilent 0 +2
    Call Validate

  ; 准备卸载程序和登记文件，尚不修改现有安装。
  SetOutPath "$PLUGINSDIR"
  ClearErrors
  WriteUninstaller "$PLUGINSDIR\Uninstall.exe"
  WriteINIStr "$PLUGINSDIR\astra.ini" "install" "id" "${ID}"
  IfErrors failed
  !insertmacro Worker 'begin "$Old" "$INSTDIR" "$Updating"'
  ${If} $Result != 0
    Goto rollback
  ${EndIf}
  ClearErrors
  SetOutPath "$INSTDIR\.incoming"
  IfErrors rollback
  SetOverwrite off
  !ifdef DELTA_FROM
    File /r "${DELTA_FILES}\*.*"
  !else
    File /r "${WORK}\dist\AstraHUD\*.*"
  !endif
  SetOverwrite on
  IfErrors rollback
  SetOutPath "$PLUGINSDIR"
  !ifdef DELTA_FROM
    !insertmacro Worker 'activate "${DELTA_FROM}"'
  !else
    !insertmacro Worker "activate"
  !endif
  StrCmp $Result 0 +2
    Goto rollback
  !ifdef TEST
    ; 中断测试停在已切换目录、尚未写入登记的窗口，不进入正式包。
    ReadEnvStr $0 ASTRA_SETUP_FAULT
    StrCmp $0 "interrupt" 0 +2
      Sleep 30000
  !endif

  ; 用 NSIS 生成快捷方式，辅助程序将这些文件与注册表作为同一次登记发布。
  ClearErrors
  SetOutPath "$INSTDIR"
  !ifdef RUST_LAUNCHER
    CreateShortcut "$PLUGINSDIR\Startup.lnk" "$INSTDIR\app\AstraLauncher.exe" "--startup" "$INSTDIR\app\AstraHUD.exe"
  !else
    CreateShortcut "$PLUGINSDIR\Startup.lnk" "$INSTDIR\app\AstraHUD.exe" "--startup"
  !endif
  CreateShortcut "$PLUGINSDIR\Menu.lnk" "$INSTDIR\app\AstraHUD.exe"
  CreateShortcut "$PLUGINSDIR\Desktop.lnk" "$INSTDIR\app\AstraHUD.exe"
  IfErrors rollback
  !insertmacro Worker "commit"
  ${If} $Result == 2
    MessageBox MB_ICONEXCLAMATION "$(Retained)" /SD IDOK
  ${ElseIf} $Result == 3
    MessageBox MB_ICONEXCLAMATION "$(CleanupPending)" /SD IDOK
  ${ElseIf} $Result != 0
    Goto rollback
  ${EndIf}
  !insertmacro SetupResult 0
  Goto done

  rollback:
    StrCpy $Failure $Result
    SetOutPath "$PLUGINSDIR"
    !insertmacro Worker "recover"
    !ifdef DELTA_FROM
      ; 旧程序尚未停止且暂存已清理，允许更新器回退完整包。
      ${If} $Failure == 24
      ${AndIf} $Result == 1
        MessageBox MB_ICONSTOP "$(DeltaBase)" /SD IDOK
        !insertmacro SetupResult 31
        Abort
      ${EndIf}
    !endif
    ${If} $Result != 0
    ${AndIf} $Result != 1
    ${AndIf} $Result != 3
      MessageBox MB_ICONSTOP "$(RecoveryFailed)" /SD IDOK
      StrCpy $Failure 8
    ${ElseIf} $Failure == 25
      MessageBox MB_ICONSTOP "$(DiskSpace)" /SD IDOK
    ${ElseIf} $Failure == 26
      MessageBox MB_ICONSTOP "$(ReservedPath)" /SD IDOK
    ${ElseIf} $Failure == 20
      MessageBox MB_ICONSTOP "$(StopFailed)" /SD IDOK
    ${ElseIf} $Failure == 21
      MessageBox MB_ICONSTOP "$(BackupFailed)" /SD IDOK
    ${ElseIf} $Old == ""
      Goto failed
    ${ElseIf} $Old != $INSTDIR
      MessageBox MB_ICONSTOP "$(MigrationFailed)" /SD IDOK
    ${ElseIf} $Failure == 22
      MessageBox MB_ICONSTOP "$(InUse)" /SD IDOK
    ${Else}
      MessageBox MB_ICONSTOP "$(Restored)" /SD IDOK
    ${EndIf}
    Goto stop
  failed:
    MessageBox MB_ICONSTOP "$(InstallFail)" /SD IDOK
  stop:
    ${If} $Failure >= 20
    ${AndIf} $Failure <= 26
      !insertmacro SetupResult $Failure
    ${Else}
      !insertmacro SetupResult 8
    ${EndIf}
    Abort
  done:
SectionEnd

Section "Uninstall"
  System::Call 'kernel32::CreateMutexW(p 0,i 0,w "Local\${ID}-Setup") p.r0 ?e'
  Pop $1
  StrCmp $1 0 0 blocked
  InitPluginsDir
  SetOutPath "$PLUGINSDIR"
  File "${WORK}\AstraSetup.exe"
  !insertmacro Worker "recover"
  IntCmp $Result 3 blocked 0 blocked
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
  !insertmacro Worker 'uninstall "$INSTDIR"'
  ${If} $Result == 2
    MessageBox MB_ICONINFORMATION "$(NotRemoved)" /SD IDOK
  ${ElseIf} $Result != 0
    Goto blocked
  ${EndIf}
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
