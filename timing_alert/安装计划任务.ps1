# 一键注册「ETF择时提醒」计划任务（右键 → 使用 PowerShell 运行）
# 注册两个时点：工作日 09:00（盘前）+ 15:10（收盘后）
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$bat  = Join-Path $here 'run_timing.bat'

if (-not (Test-Path $bat)) {
    Write-Host "找不到 $bat" -ForegroundColor Red
    Read-Host '按回车退出'; exit 1
}

$taskName = 'ETF择时提醒'
try {
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue

    # 同一个 bat，靠参数区分时点；也可不传参数（自动按当前时间选）
    $a1 = New-ScheduledTaskAction -Execute $bat -Argument '--slot pre_open'
    $a2 = New-ScheduledTaskAction -Execute $bat -Argument '--slot post_close'
    $t1 = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At 09:00
    $t2 = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At 15:10
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 10)

    Register-ScheduledTask -TaskName $taskName -Action @($a1, $a2) -Trigger @($t1, $t2) `
        -Settings $settings -Description 'ETF择时每日提醒：盘前09:00 + 收盘后15:10' -Force | Out-Null

    Write-Host ''
    Write-Host "✓ 已注册计划任务：$taskName" -ForegroundColor Green
    Write-Host '  运行时间：每个工作日 09:00（盘前） + 15:10（收盘后）'
    Write-Host '  立即测试盘前：' -NoNewline; Write-Host "schtasks /run /tn '$taskName'" -ForegroundColor Yellow
    Write-Host '  查看日志：' -NoNewline; Write-Host (Join-Path $here 'timing.log') -ForegroundColor Yellow
} catch {
    Write-Host "注册失败：$_" -ForegroundColor Red
    Write-Host '提示：需要以管理员身份运行 PowerShell，或手动在「任务计划程序」中创建两个触发器。' -ForegroundColor Yellow
}
Write-Host ''
Read-Host '按回车退出'