# Create a multi-resolution Windows icon from the Argus shield.
function New-ArgusAppIcon([string]$Path) {
    Add-Type -AssemblyName System.Drawing
    $sizes = @(16, 20, 24, 32, 40, 48, 64, 128)
    $file = [IO.BinaryWriter]::new([IO.File]::Create($Path))
    try {
        $file.Write([uint16]0)
        $file.Write([uint16]1)
        $file.Write([uint16]$sizes.Count)
        $offset = 6 + 16 * $sizes.Count
        $contents = [Collections.Generic.List[byte[]]]::new()
        foreach ($size in $sizes) {
            $bitmap = [Drawing.Bitmap]::new($size, $size)
            $graphics = [Drawing.Graphics]::FromImage($bitmap)
            $buffer = [IO.MemoryStream]::new()
            $mint = [Drawing.SolidBrush]::new([Drawing.Color]::FromArgb(46,200,170))
            $ink = [Drawing.SolidBrush]::new([Drawing.Color]::FromArgb(16,38,53))
            try {
                $graphics.SmoothingMode = [Drawing.Drawing2D.SmoothingMode]::AntiAlias
                $graphics.ScaleTransform(($size / 64.0), ($size / 64.0))
                $graphics.FillPolygon($mint, [Drawing.Point[]]@(
                    [Drawing.Point]::new(32,1), [Drawing.Point]::new(60,11),
                    [Drawing.Point]::new(57,36), [Drawing.Point]::new(48,51),
                    [Drawing.Point]::new(32,63), [Drawing.Point]::new(16,51),
                    [Drawing.Point]::new(7,36), [Drawing.Point]::new(4,11)))
                $graphics.FillPolygon($ink, [Drawing.Point[]]@(
                    [Drawing.Point]::new(13,43), [Drawing.Point]::new(28,13),
                    [Drawing.Point]::new(36,13), [Drawing.Point]::new(51,43),
                    [Drawing.Point]::new(41,43), [Drawing.Point]::new(32,25),
                    [Drawing.Point]::new(23,43)))
                $graphics.FillEllipse([Drawing.Brushes]::White,27,36,10,10)
                $bitmap.Save($buffer,[Drawing.Imaging.ImageFormat]::Png)
                $contents.Add($buffer.ToArray())
                $file.Write([byte]$size)
                $file.Write([byte]$size)
                $file.Write([uint16]0)
                $file.Write([uint16]1)
                $file.Write([uint16]32)
                $file.Write([uint32]$buffer.Length)
                $file.Write([uint32]$offset)
                $offset += $buffer.Length
            } finally {
                $graphics.Dispose()
                $bitmap.Dispose()
                $buffer.Dispose()
                $mint.Dispose()
                $ink.Dispose()
            }
        }
        foreach ($entry in $contents) { $file.Write([byte[]]$entry) }
    } finally { $file.Dispose() }
}
