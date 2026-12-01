; JDrop V4.8.4 安装器 —— Inno Setup 标准向导
; 单一分发产物：双击 → 选目录 → 安装 → 自动启动；覆盖安装保留用户数据。
#define MyAppName "JDrop"
#define MyAppSubtitle "局域网传输助手"
#define MyAppVersion "4.8.4"
#define MyAppPublisher "小囧同学"
#define MyAppURL "https://github.com/JIONGLEO/JDrop"
#define MyAppExeName "JDrop.exe"
#define MyLauncher "JDropLauncher.exe"

[Setup]
AppId={{8E4D2A71-9C3B-4F65-9D48-484000000001}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion} · {#MyAppSubtitle}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}/releases
DefaultDirName=E:\JDropanzhuang
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
DisableWelcomePage=no
OutputDir=..\dist
OutputBaseFilename=JDrop_V4.8.4_Setup
SetupIconFile=..\resources\app_icon.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName} · {#MyAppSubtitle}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
VersionInfoVersion=4.8.4.0
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription={#MyAppName} · {#MyAppSubtitle} 安装程序
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion=4.8.4.0
; 运行中检测：主程序持有该互斥量；安装时自动请求关闭旧版
AppMutex=LAN_Drop_XiaoJiong_SingleInstance
CloseApplications=yes
RestartApplications=no
AllowNoIcons=yes
ChangesAssociations=no

[Languages]
Name: "chs"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务："

[Files]
Source: "..\dist\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\dist\{#MyLauncher}"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
; 快捷方式指向启动器：更新覆盖 JDrop.exe 时不被快捷方式占用，且能补完断电遗留更新
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyLauncher}"; WorkingDir: "{app}"; IconFilename: "{app}\{#MyAppExeName}"; Tasks: desktopicon; Comment: "{#MyAppName} · {#MyAppSubtitle}"
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyLauncher}"; WorkingDir: "{app}"; IconFilename: "{app}\{#MyAppExeName}"; Comment: "{#MyAppName} · {#MyAppSubtitle}"
Name: "{group}\卸载 {#MyAppName}"; Filename: "{uninstallexe}"

[Run]
Filename: "{app}\{#MyLauncher}"; WorkingDir: "{app}"; Description: "立即运行 {#MyAppName}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; 仅清理安装目录内程序文件；用户数据在 user_data（与安装目录无关），不受影响
Type: filesandordirs; Name: "{app}"

[Code]
procedure InitializeWizard();
begin
  // E 盘不可用时回退到用户程序目录，避免向导卡死
  if not DirExists('E:\') then
    WizardForm.DirEdit.Text := ExpandConstant('{autopf}\JDrop');
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  RC: Integer;
begin
  Result := '';
  // 覆盖升级：先礼后兵关闭运行中的旧版（托盘程序对 WM_CLOSE 可能只隐藏，需兜底强杀）
  if CheckForMutexes('LAN_Drop_XiaoJiong_SingleInstance') or
     CheckForMutexes('Global\LAN_Drop_XiaoJiong_SingleInstance') then
  begin
    Exec('taskkill.exe', '/IM JDrop.exe', '', SW_HIDE, ewWaitUntilTerminated, RC);
    Sleep(1500);
    if CheckForMutexes('LAN_Drop_XiaoJiong_SingleInstance') or
       CheckForMutexes('Global\LAN_Drop_XiaoJiong_SingleInstance') then
    begin
      Exec('taskkill.exe', '/F /IM JDrop.exe', '', SW_HIDE, ewWaitUntilTerminated, RC);
      Sleep(800);
    end;
  end;
end;
