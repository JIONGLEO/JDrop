; JDrop V4.9 安装器 —— Inno Setup 标准向导
; 单一分发产物：双击 → 选目录 → 安装 → 自动启动；覆盖安装保留用户数据。
#define MyAppName "JDrop"
#define MyAppSubtitle "局域网传输助手"
#define MyAppVersion "5.3.1.0"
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
; V4.13.2：默认目录改为用户程序目录，不再硬编码 E 盘。
; 仅当 E 盘存在且为固定磁盘时，由 InitializeWizard 作为推荐路径填入。
DefaultDirName={autopf}\JDrop
DefaultGroupName={#MyAppName}
; V4.13.3：首装显示"选择安装目录"，覆盖安装自动沿用上次目录不再重复询问
UsePreviousAppDir=yes
UsePreviousTasks=yes
DisableDirPage=auto
DisableProgramGroupPage=yes
DisableWelcomePage=no
OutputDir=..\dist
OutputBaseFilename=JDrop_V5.3.1.0_Setup
SetupIconFile=..\resources\app_icon.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName} · {#MyAppSubtitle}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
VersionInfoVersion=5.3.1.0
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription={#MyAppName} · {#MyAppSubtitle} 安装程序
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion=5.3.1.0
; V4.10-beta3：移除 AppMutex 拦截弹窗（静默安装遇旧实例会弹"请手动关闭"
; 并默认取消退出，违背"一键杀旧版直接更新"需求）。旧实例处理全部由
; PrepareToInstall 自动完成：IPC 优雅退出 → 按安装目录路径强杀 → 继续覆盖。
CloseApplications=yes
RestartApplications=no
AllowNoIcons=yes
ChangesAssociations=yes

[Languages]
Name: "chs"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务："
; V4.13.3：卸载页可选彻底清理个人数据，默认不勾选防误删
Name: "purgedata"; Description: "同时删除全部个人数据（会话记录、传输台账、配置）"; GroupDescription: "卸载选项："; Flags: unchecked

[Files]
Source: "..\resources\brand\JDrop_Logo_V2.ico"; DestDir: "{app}"; DestName: "JDrop-5.2.ico"; Flags: ignoreversion
Source: "..\dist\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\dist\{#MyLauncher}"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
; 快捷方式指向启动器：更新覆盖 JDrop.exe 时不被快捷方式占用，且能补完断电遗留更新
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyLauncher}"; WorkingDir: "{app}"; IconFilename: "{app}\JDrop-5.2.ico"; Tasks: desktopicon; Comment: "{#MyAppName} · {#MyAppSubtitle}"
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyLauncher}"; WorkingDir: "{app}"; IconFilename: "{app}\JDrop-5.2.ico"; Comment: "{#MyAppName} · {#MyAppSubtitle}"
Name: "{group}\卸载 {#MyAppName}"; Filename: "{uninstallexe}"

[Run]
; V4.13.3：加 postinstall 让完成页出现可勾选的"立即运行"（正常安装程序形态）。
; 刻意保留静默安装时的自动拉起 —— V4.10-beta3 起这就是覆盖更新的既定行为，
; 加 skipifsilent 会让自动更新后用户看不到新版，属于回退。
Filename: "{app}\{#MyLauncher}"; WorkingDir: "{app}"; Description: "立即运行 {#MyAppName}"; Flags: postinstall nowait

[UninstallRun]
; V4.13.2：开机自启写在 HKCU\Software\Microsoft\Windows\CurrentVersion\Run 的 "JDrop" 值。
; 此前卸载不清理，卸载后每次开机 Windows 都会尝试拉起一个已不存在的程序。
Filename: "{cmd}"; Parameters: "/c reg delete ""HKCU\Software\Microsoft\Windows\CurrentVersion\Run"" /v JDrop /f"; Flags: runhidden; RunOnceId: "DelAutostart"

[UninstallDelete]
; 仅清理安装目录内程序文件；用户数据默认保留（在 %LOCALAPPDATA%，与安装目录无关）
Type: filesandordirs; Name: "{app}"
; V4.13.3：仅当用户在卸载向导勾选"同时删除个人数据"时才清
Type: filesandordirs; Name: "{localappdata}\XiaoJiong\LANDrop"; Tasks: purgedata

[Code]
procedure InitializeWizard();
begin
  // V4.13.2：默认目录已改为 {autopf}\JDrop，不再按盘符猜测安装位置；
  // 需要装到其它盘的用户在向导里自行改路径即可。
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  RC: Integer;
  I: Integer;
  AppDir: String;
begin
  Result := '';
  AppDir := ExpandConstant('{app}');
  // V4.9.5：覆盖升级先经 IPC 请求旧实例优雅退出（等待传输收尾），
  // 不再直接 taskkill 按映像名通杀（会误杀其他目录的便携版、中断传输）
  if CheckForMutexes('Global\LAN_Drop_XiaoJiong_SingleInstance') then
  begin
    Exec('powershell.exe',
      '-NoProfile -Command "try { $c = New-Object Net.Sockets.TcpClient(''127.0.0.1'', 39877); ' +
      '$b = [Text.Encoding]::UTF8.GetBytes(''{\"cmd\":\"quit\"}''); $s = $c.GetStream(); ' +
      '$s.Write($b, 0, $b.Length); Start-Sleep -Milliseconds 800; $c.Close() } catch {}"',
      '', SW_HIDE, ewWaitUntilTerminated, RC);
    for I := 0 to 19 do
    begin
      if not CheckForMutexes('Global\LAN_Drop_XiaoJiong_SingleInstance') then Break;
      Sleep(500);
    end;
    // 兜底：仅强杀本安装目录内的进程（按路径过滤，不误伤便携版）
    // V4.10-beta3：同时覆盖 JDropLauncher（旧版更新器可能驻留）
    if CheckForMutexes('Global\LAN_Drop_XiaoJiong_SingleInstance') then
    begin
      Exec('powershell.exe',
        '-NoProfile -Command "Get-Process JDrop,JDropLauncher -ErrorAction SilentlyContinue | ' +
        'Where-Object { $_.Path -and $_.Path.StartsWith(''' + AppDir + ''', ' +
        '[StringComparison]::OrdinalIgnoreCase) } | Stop-Process -Force"',
        '', SW_HIDE, ewWaitUntilTerminated, RC);
      Sleep(800);
    end;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Manifest: String;
begin
  // V4.9.5：安装链写入 install.json（应用内更新据此识别安装版；
  // 旧版只释放 exe，全新安装被误判为便携版导致无法覆盖更新）
  if CurStep = ssPostInstall then
  begin
    Manifest := '{"installer":"JDrop_V5.3.1.0_Setup","version":"5.3.1.0"}';
    SaveStringToFile(ExpandConstant('{app}\install.json'), Manifest, False);
    // V4.9.5：清除旧版遗留的待应用更新清单——否则启动器补完时会把
    // 刚装好的新版覆盖回旧版更新包（降级）
    DeleteFile(ExpandConstant('{app}\pending.json'));
  end;
end;

