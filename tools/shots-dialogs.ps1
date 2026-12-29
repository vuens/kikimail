$ErrorActionPreference = 'Stop'
$root = 'C:\Users\MR-K\Doubao\chats\2026-12-26\new-chat-3\kikimail-rs'
Set-Location $root
$items = @(
    @{ n = 'set';   js = '(async()=>{await km.openSettings(); return 1})()' },
    @{ n = 'acct';  js = '(async()=>{await km.openAcct(); return 1})()' },
    @{ n = 'accedit'; js = '(async()=>{await km.openAccEdit(Number(km.state.accounts[0].id)); return 1})()' },
    @{ n = 'compose'; js = '(async()=>{await km.openCompose(); return 1})()' },
    @{ n = 'rules'; js = '(async()=>{await km.openRules(); return 1})()' },
    @{ n = 'ruleedit'; js = '(async()=>{await km.openRuleEditor(); return 1})()' },
    @{ n = 'recent'; js = '(async()=>{await km.openRecent(); return 1})()' },
    @{ n = 'dav';   js = '(async()=>{await km.openDav(); return 1})()' },
    @{ n = 'shortcuts'; js = '(async()=>{await km.openShortcuts(); return 1})()' },
    @{ n = 'about'; js = '(async()=>{await km.openAbout(); return 1})()' },
    @{ n = 'labels'; js = '(async()=>{await km.openLabMgr(); return 1})()' },
    @{ n = 'auth';  js = '(async()=>{await km.openAuthSettings(); return 1})()' }
)
foreach ($it in $items) {
    $expr = '(()=>{document.querySelectorAll(".compose").forEach(e=>{e.hidden=true});' + $it.js + '})()'
    $out = "D:\My\Temp\kmrs5-$($it.n).png"
    pwsh -NoProfile -File tools\cdp-menu-shot.ps1 -Port 9333 -Expr $expr -Out $out -Delay 420
}
