; StockAlert Inno Setup Script
; Professional installer with desktop shortcut and launch-after-install options

#define MyAppName "AI StockAlert"
#define MyAppVersion "4.1.0"
#define MyAppPublisher "CUSHLABS.AI"
#define MyAppURL "https://cushlabs.ai"
#define MyAppExeName "StockAlert.exe"
#define MyAppDescription "AI StockAlert: Stock price monitoring with Windows notifications"

[Setup]
; Unique application ID - DO NOT CHANGE after first release
AppId={{52ED9883-9713-4F05-8B5A-E78A7D1DD992}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
; Allow user to disable Start Menu folder
AllowNoIcons=yes
; Skip license and readme pages for faster install
DisableDirPage=yes
DisableProgramGroupPage=yes
; Output settings
OutputDir=dist
OutputBaseFilename=StockAlert-{#MyAppVersion}-Setup
; Compression
Compression=lzma2/ultra64
SolidCompression=yes
; Modern look
WizardStyle=modern
; Icon
SetupIconFile=stock_alert.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
; Privileges - install for current user by default (no admin needed)
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
; Minimum Windows version (Windows 10)
MinVersion=10.0

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
; Desktop shortcut - checked by default
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
; Start Menu shortcut - checked by default
Name: "startmenu"; Description: "Create a Start Menu shortcut"; GroupDescription: "{cm:AdditionalIcons}"
; Start with Windows - checked by default (recommended)
Name: "autostart"; Description: "Start with Windows (recommended)"; GroupDescription: "Startup:"

[Files]
; Main application files from cx_Freeze build
Source: "build\exe.win-amd64-3.12\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; Application icon (for shortcuts)
Source: "stock_alert.ico"; DestDir: "{app}"; Flags: ignoreversion
; Environment template for user configuration
Source: ".env.example"; DestDir: "{app}"; Flags: ignoreversion
; NOTE: Don't use "Flags: ignoreversion" on any shared system files

[Icons]
; Start Menu shortcut - ALWAYS created (not tied to task)
; AppUserModelID must match the ID set in src/stockalert/__main__.py so Windows
; ties the running window to this shortcut (icon, grouping, pinning).
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\stock_alert.ico"; AppUserModelID: "CushLabs.StockAlert.MainApp.2026.v1"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
; Desktop shortcut - optional (user can choose)
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\stock_alert.ico"; Tasks: desktopicon
; Windows Startup shortcut - starts minimized to tray on login
Name: "{userstartup}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Parameters: "--tray"; IconFilename: "{app}\stock_alert.ico"; Tasks: autostart

[Run]
; Launch after install - checked by default
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Clean up config and logs on uninstall (optional - user data)
Type: files; Name: "{app}\config.json"
Type: files; Name: "{app}\*.log"
Type: dirifempty; Name: "{app}"
; Remove startup shortcuts on uninstall (current and legacy names)
Type: files; Name: "{userstartup}\{#MyAppName}.lnk"
Type: files; Name: "{userstartup}\StockAlert.lnk"

[Code]
// Custom code for additional functionality

function InitializeSetup(): Boolean;
begin
  Result := True;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    // Post-install actions if needed
  end;
end;
