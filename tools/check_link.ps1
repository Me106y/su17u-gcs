# SU17U-GCS 链路自检：快速判断「笔记本 ↔ 图传 ↔ 机载电脑/吊舱 ↔ 飞控」是否通
param([switch]$Wait, [switch]$Scan)

$ErrorActionPreference = 'Continue'
$okColor = 'Green'; $badColor = 'Red'; $warnColor = 'Yellow'

function Line($name, $ok, $detail) {
    $color = if ($ok) { $okColor } else { $badColor }
    Write-Host ('  {0,-28} {1}  {2}' -f $name, $(if ($ok) { '[OK]  ' } else { '[FAIL]' }), $detail) -ForegroundColor $color
}
function Note($text) { Write-Host ('  ' + $text) -ForegroundColor $warnColor }

Write-Host '=== SU17U-GCS 链路自检 ===' -ForegroundColor Cyan
Write-Host ''

# 1. 网卡
Write-Host '[1] 本机网卡'
$ips = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' }
foreach ($ip in $ips) { Write-Host ("  {0,-12} {1}/{2}" -f $ip.InterfaceAlias, $ip.IPAddress, $ip.PrefixLength) }
$target = $ips | Where-Object { $_.IPAddress -eq '192.168.1.123' }
if ($target) { Line '地面站 IP 配置' $true '192.168.1.123/24（符合官方文档）' } else { Line '地面站 IP 配置' $false '未找到 192.168.1.123，请检查以太网适配器' }

# 2. 链路主机
Write-Host ''
Write-Host '[2] 飞机侧主机'
$hosts = @(
    @{ IP = '192.168.1.200'; Name = '图传模块（管理页）' },
    @{ IP = '192.168.1.88';  Name = '机载电脑' },
    @{ IP = '192.168.1.99';  Name = '吊舱/云台' },
    @{ IP = '192.168.1.1';   Name = '网关' }
)
$alive = @{}
foreach ($h in $hosts) {
    $ok = Test-Connection -ComputerName $h.IP -Count 1 -Quiet -ErrorAction SilentlyContinue
    $alive[$h.IP] = $ok
    Line $h.Name $ok $h.IP
}

# 3. 端口
Write-Host ''
Write-Host '[3] 关键端口'
$ports = @(
    @{ IP = '192.168.1.88'; Port = 55555; Name = '官方 GCS 控制端口' },
    @{ IP = '192.168.1.99'; Port = 1234;  Name = '吊舱 RTSP' },
    @{ IP = '192.168.1.88'; Port = 22;    Name = '机载 SSH' }
)
foreach ($p in $ports) {
    if (-not $alive[$p.IP]) { Line $p.Name $false ($p.IP + ':' + $p.Port + '（主机不在线，跳过）'); continue }
    $r = Test-NetConnection -ComputerName $p.IP -Port $p.Port -InformationLevel Quiet -WarningAction SilentlyContinue
    Line $p.Name $r ($p.IP + ':' + $p.Port)
}

# 4. RTSP 画面
Write-Host ''
Write-Host '[4] 吊舱视频流'
$ffprobe = Get-Command ffprobe -ErrorAction SilentlyContinue
if (-not $ffprobe) { Line 'ffprobe' $false '未安装 ffmpeg/ffprobe' }
elseif (-not $alive['192.168.1.99']) { Line 'RTSP 探测' $false '吊舱不在线，无法探测' }
else {
    $url = 'rtsp://192.168.1.99:1234/test.sdp'
    $out = & ffprobe -v error -rtsp_transport tcp -show_entries stream=codec_name,width,height,avg_frame_rate -of default=nw=1 -timeout 8 $url 2>&1
    $text = ($out | Out-String).Trim()
    if ($text -match 'codec_name') { Line 'RTSP 探测' $true $text.Replace("`n", ' / ') } else { Line 'RTSP 探测' $false $text }
}

# 5. 飞控 MAVLink
Write-Host ''
Write-Host '[5] 飞控 MAVLink (UDP 1120)'
$udp = $null
try {
    $udp = New-Object System.Net.Sockets.UdpClient 1120
    $udp.Client.ReceiveTimeout = 2500
    $ep = New-Object System.Net.IPEndPoint([System.Net.IPAddress]::Any, 0)
    $bytes = $udp.Receive([ref]$ep)
    Line 'MAVLink 数据' $true ("收到 $($bytes.Length) 字节，来自 $($ep.Address):$($ep.Port)")
} catch {
    Line 'MAVLink 数据' $false '2.5 秒内无数据（机载电脑未上线或飞控未转发）'
} finally {
    if ($udp) { $udp.Close() }
}

# 6. 可选：全网段扫描
if ($Scan) {
    Write-Host ''
    Write-Host '[6] 网段扫描 192.168.1.0/24'
    $tasks = @()
    for ($i = 1; $i -le 254; $i++) {
        $p = New-Object System.Net.NetworkInformation.Ping
        $tasks += [pscustomobject]@{ IP = "192.168.1.$i"; Task = $p.SendPingAsync("192.168.1.$i", 300) }
    }
    Start-Sleep -Milliseconds 1200
    $found = $tasks | Where-Object { $_.Task.IsCompleted -and $_.Task.Result.Status -eq 'Success' } | ForEach-Object { $_.IP }
    Write-Host ('  在线: ' + ($found -join ', '))
}

# 结论
Write-Host ''
$aircraftOk = $alive['192.168.1.88'] -or $alive['192.168.1.99']
if ($aircraftOk) {
    Write-Host '结论：飞机侧主机在线，可以启动地面站（launch.ps1）。' -ForegroundColor Green
} elseif ($alive['192.168.1.200']) {
    Write-Host '结论：图传模块在线，但飞机侧（机载电脑/吊舱）不在线。' -ForegroundColor Yellow
    Note '请检查：飞机电池是否上电 / 机载电脑是否启动（约 60s）/ 机载到图传模块的网线'
} else {
    Write-Host '结论：图传链路未建立。' -ForegroundColor Red
    Note '请检查：地面端图传模块电源、网线是否插在笔记本以太网口、飞机端图传模块电源'
}

if ($Wait) { Write-Host ''; Read-Host '按回车键关闭' }
