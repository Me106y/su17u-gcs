# 生成应用图标（多尺寸 ICO，PNG 压缩条目），可重复执行
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing

$root = Split-Path -Parent $PSScriptRoot
$assets = Join-Path $root 'assets'
New-Item -ItemType Directory -Path $assets -Force | Out-Null
$icoPath = Join-Path $assets 'icon.ico'
$pngPath = Join-Path $assets 'icon-256.png'

function New-IconBitmap([int]$size) {
    $bmp = New-Object System.Drawing.Bitmap($size, $size)
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $g.Clear([System.Drawing.Color]::Transparent)

    $pad = [Math]::Max(1, [int]($size * 0.04))
    $rect = New-Object System.Drawing.Rectangle($pad, $pad, ($size - 2 * $pad), ($size - 2 * $pad))
    $radius = [int]($size * 0.22)
    $path = New-Object System.Drawing.Drawing2D.GraphicsPath
    $d = $radius * 2
    $path.AddArc($rect.X, $rect.Y, $d, $d, 180, 90)
    $path.AddArc($rect.Right - $d, $rect.Y, $d, $d, 270, 90)
    $path.AddArc($rect.Right - $d, $rect.Bottom - $d, $d, $d, 0, 90)
    $path.AddArc($rect.X, $rect.Bottom - $d, $d, $d, 90, 90)
    $path.CloseFigure()
    $bg = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 11, 18, 32))
    $g.FillPath($bg, $path)

    $cx = $size / 2.0
    $cy = $size / 2.0
    $arm = $size * 0.26
    $rotor = [Math]::Max(1.5, $size * 0.065)
    $pen = New-Object System.Drawing.Pen([System.Drawing.Color]::FromArgb(255, 34, 211, 238), [Math]::Max(1.0, $size * 0.035))
    $pen.StartCap = [System.Drawing.Drawing2D.LineCap]::Round
    $pen.EndCap = [System.Drawing.Drawing2D.LineCap]::Round
    $points = @(
        @(($cx - $arm), ($cy - $arm)), @(($cx + $arm), ($cy + $arm)),
        @(($cx - $arm), ($cy + $arm)), @(($cx + $arm), ($cy - $arm))
    )
    $g.DrawLine($pen, [float]$points[0][0], [float]$points[0][1], [float]$points[1][0], [float]$points[1][1])
    $g.DrawLine($pen, [float]$points[2][0], [float]$points[2][1], [float]$points[3][0], [float]$points[3][1])

    $rotorBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 34, 211, 238))
    foreach ($p in $points) {
        $g.FillEllipse($rotorBrush, [float]($p[0] - $rotor), [float]($p[1] - $rotor), [float]($rotor * 2), [float]($rotor * 2))
    }
    $bodyBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 245, 158, 11))
    $bw = $size * 0.17
    $bh = $size * 0.24
    $g.FillEllipse($bodyBrush, [float]($cx - $bw / 2), [float]($cy - $bh / 2), [float]$bw, [float]$bh)

    if ($size -ge 48) {
        $font = New-Object System.Drawing.Font('Segoe UI', [float]($size * 0.14), [System.Drawing.FontStyle]::Bold)
        $textBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(230, 226, 232, 240))
        $fmt = New-Object System.Drawing.StringFormat
        $fmt.Alignment = [System.Drawing.StringAlignment]::Center
        $fmt.LineAlignment = [System.Drawing.StringAlignment]::Far
        $g.DrawString('S17', $font, $textBrush, (New-Object System.Drawing.RectangleF(0, ($size * 0.56), $size, ($size * 0.38))), $fmt)
    }

    $g.Dispose()
    return $bmp
}

# 主 PNG（README/文档用）
$bmp256 = New-IconBitmap 256
$bmp256.Save($pngPath, [System.Drawing.Imaging.ImageFormat]::Png)
$bmp256.Dispose()

# 多尺寸 ICO
$sizes = @(16, 24, 32, 48, 64, 128, 256)
$pngs = @()
foreach ($s in $sizes) {
    $b = New-IconBitmap $s
    $ms = New-Object System.IO.MemoryStream
    $b.Save($ms, [System.Drawing.Imaging.ImageFormat]::Png)
    $pngs += , @{ Size = $s; Bytes = $ms.ToArray() }
    $ms.Dispose(); $b.Dispose()
}

$ms = New-Object System.IO.MemoryStream
$bw = New-Object System.IO.BinaryWriter($ms)
$bw.Write([UInt16]0)            # reserved
$bw.Write([UInt16]1)            # type = icon
$bw.Write([UInt16]$pngs.Count)  # count
$offset = 6 + 16 * $pngs.Count
foreach ($p in $pngs) {
    $dim = if ($p.Size -ge 256) { 0 } else { $p.Size }
    $bw.Write([Byte]$dim)       # width
    $bw.Write([Byte]$dim)       # height
    $bw.Write([Byte]0)          # color count
    $bw.Write([Byte]0)          # reserved
    $bw.Write([UInt16]1)        # planes
    $bw.Write([UInt16]32)       # bpp
    $bw.Write([UInt32]$p.Bytes.Length)
    $bw.Write([UInt32]$offset)
    $offset += $p.Bytes.Length
}
foreach ($p in $pngs) { $bw.Write($p.Bytes) }
$bw.Flush()
[System.IO.File]::WriteAllBytes($icoPath, $ms.ToArray())
$ms.Dispose()

Write-Host "icon: $icoPath ($((Get-Item $icoPath).Length) bytes)"
Write-Host "png : $pngPath"
