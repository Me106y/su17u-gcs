"""WGS84 瓦片地图（Web Mercator / XYZ），带内存+磁盘缓存与离线降级。

约束 C6：
- 只允许 WGS84 底图（OSM / Esri World Imagery / 天地图），**禁止 GCJ-02 底图**（高德/腾讯/百度）。
- 瓦片 URL 模板见 TILE_PROVIDERS；天地图需在 config.json 填 `map_key`。

离线策略：
- 瓦片落盘到 `cache/tiles/<z>/<x>/<y>.png`，已缓存区域断网仍可显示；
- 无瓦片时绘制深色网格 + 相对位置要素，界面不崩。
"""
from __future__ import annotations

import logging
import math
from pathlib import Path
from typing import Dict, Optional, Tuple

from PyQt5.QtCore import QPointF, QRectF, Qt, QTimer, QUrl, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QPainter, QPen, QPixmap, QPolygonF
from PyQt5.QtNetwork import QNetworkAccessManager, QNetworkRequest
from PyQt5.QtWidgets import QSizePolicy, QTabWidget, QVBoxLayout, QWidget

from app.config import Config
from app.core import geo, tilemath

log = logging.getLogger(__name__)

TILE = tilemath.TILE_SIZE

# 全部为 WGS84 底图；高德/腾讯/百度为 GCJ-02/BD-09，禁止使用（C6）
TILE_PROVIDERS = {
    "osm": {
        "name": "OpenStreetMap",
        "url": "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
        "attribution": "© OpenStreetMap contributors",
        "max_zoom": 19,
    },
    "esri": {
        "name": "Esri World Imagery",
        "url": "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        "attribution": "© Esri World Imagery",
        "max_zoom": 19,
    },
    "tianditu": {
        "name": "天地图影像",
        "url": ("https://t0.tianditu.gov.cn/img_w/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0"
                "&LAYER=img&STYLE=default&TILEMATRIXSET=w&FORMAT=tiles"
                "&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}&tk={key}"),
        "attribution": "© 天地图",
        "max_zoom": 18,
    },
}


class TileMap(QWidget):
    """以飞机位置为中心的可缩放/可拖动瓦片地图；单击选择目标点。"""

    targetClicked = pyqtSignal(float, float)

    def __init__(self, cfg: Config, parent=None) -> None:
        super().__init__(parent)
        self.cfg = cfg
        self.provider = TILE_PROVIDERS.get(cfg.map_provider, TILE_PROVIDERS["osm"])
        self._zoom = int(max(3, min(self.provider["max_zoom"], cfg.map_zoom)))
        # 无真实定位前不显示任何地图位置（不预置任何"默认坐标"）
        self._center: Optional[Tuple[float, float]] = None
        self.follow = True
        self._home: Optional[Tuple[float, float]] = None
        self._plane: Optional[Tuple[float, float]] = None
        self._target: Optional[Tuple[float, float]] = None
        self._yaw = 0.0
        self._pix: Dict[Tuple[int, int, int], QPixmap] = {}
        self._pending: set = set()
        self._missing: set = set()
        self._replies: set = set()
        self._pump_scheduled = False
        self._fail = 0
        self._drag_from: Optional[QPointF] = None
        self._drag_center: Optional[Tuple[float, float]] = None
        self._drag_dist = 0.0
        self._net = QNetworkAccessManager(self)
        self._cache_dir = cfg.map_cache_path
        self.setMinimumHeight(220)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setFocusPolicy(Qt.StrongFocus)

    # ------------------------------------------------------------------
    def update_context(self, home: Optional[Tuple[float, float]], plane: Optional[Tuple[float, float]],
                       yaw: float, target: Optional[Tuple[float, float]]) -> None:
        self._home, self._plane, self._yaw, self._target = home, plane, yaw, target
        if plane and self.follow:
            self._center = plane
        elif self._center is None and home:
            # 有起飞点但飞机位置暂缺时，以起飞点为中心
            self._center = home
        self.update()

    def set_zoom(self, z: int) -> None:
        self._zoom = max(3, min(self.provider["max_zoom"], z))
        self.update()

    def recenter(self) -> None:
        self.follow = True
        if self._plane:
            self._center = self._plane
        self.update()

    # ------------------------------------------------------------------
    # 瓦片网络与缓存
    # ------------------------------------------------------------------
    def _tile_path(self, z: int, x: int, y: int) -> Path:
        return self._cache_dir / str(z) / str(x) / f"{y}.png"

    def _get_tile(self, z: int, x: int, y: int) -> Optional[QPixmap]:
        """只查缓存；缺失时记入待下载队列，由 _pump 延后发请求。

        不能在这里（paintEvent 内）直接创建网络请求：实测会在 Qt 网络回调中重入
        paint/网络栈导致 access violation 崩溃。
        """
        key = (z, x, y)
        pm = self._pix.get(key)
        if pm is not None:
            return pm
        path = self._tile_path(z, x, y)
        if path.exists():
            pm = QPixmap(str(path))
            if not pm.isNull():
                self._pix[key] = pm
                return pm
        self._missing.add(key)
        self._schedule_pump()
        return None

    def _schedule_pump(self) -> None:
        if self._pump_scheduled:
            return
        self._pump_scheduled = True
        QTimer.singleShot(30, self._pump)

    def _pump(self) -> None:
        self._pump_scheduled = False
        for z, x, y in list(self._missing):
            key = (z, x, y)
            self._missing.discard(key)
            if key in self._pix or key in self._pending:
                continue
            path = self._tile_path(z, x, y)
            if path.exists():
                pm = QPixmap(str(path))
                if not pm.isNull():
                    self._pix[key] = pm
                    continue
            self._request_tile(z, x, y, path)

    def _request_tile(self, z: int, x: int, y: int, path: Path) -> None:
        key = (z, x, y)
        self._pending.add(key)
        url = self.provider["url"].format(z=z, x=x, y=y, key=getattr(self.cfg, "map_key", "") or "")
        req = QNetworkRequest(QUrl(url))
        req.setRawHeader(b"User-Agent", b"SU17U-GCS/0.2 (research drone ground station)")
        reply = self._net.get(req)
        self._replies.add(reply)

        def on_finished() -> None:
            self._pending.discard(key)
            self._replies.discard(reply)
            data = b""
            try:
                data = bytes(reply.readAll())
            except Exception:  # noqa: BLE001
                data = b""
            if data:
                pm = QPixmap()
                if pm.loadFromData(data) and not pm.isNull():
                    self._pix[key] = pm
                    try:
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_bytes(data)
                    except OSError:
                        pass
                else:
                    self._fail += 1
            else:
                self._fail += 1
            QTimer.singleShot(0, self.update)
            QTimer.singleShot(0, reply.deleteLater)

        reply.finished.connect(on_finished)

    # ------------------------------------------------------------------
    # 坐标换算
    # ------------------------------------------------------------------
    def _center_px(self) -> Optional[Tuple[float, float]]:
        if self._center is None:
            return None
        return tilemath.lonlat_to_pixel(self._center[0], self._center[1], self._zoom)

    def _screen(self, lat: float, lon: float) -> Optional[QPointF]:
        c = self._center_px()
        if c is None:
            return None
        cx, cy = c
        x, y = tilemath.lonlat_to_pixel(lat, lon, self._zoom)
        return QPointF(x - cx + self.width() / 2, y - cy + self.height() / 2)

    def _screen_to_lonlat(self, pos: QPointF) -> Optional[Tuple[float, float]]:
        c = self._center_px()
        if c is None:
            return None
        cx, cy = c
        x = cx + pos.x() - self.width() / 2
        y = cy + pos.y() - self.height() / 2
        return tilemath.pixel_to_lonlat(x, y, self._zoom)

    # ------------------------------------------------------------------
    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#0b1220"))
        c = self._center_px()
        if c is None:
            # 没有真实定位数据时不显示地图位置（不预置任何"默认坐标"）
            p.setPen(QColor("#6b7280"))
            p.setFont(QFont("Microsoft YaHei", 10))
            p.drawText(self.rect(), Qt.AlignCenter,
                       "等待 GPS 定位…\n（连接飞控并取得有效定位后显示地图）")
            p.end()
            return
        cx, cy = c
        left = cx - self.width() / 2
        top = cy - self.height() / 2
        tx0, ty0 = int(left // TILE), int(top // TILE)
        tx1, ty1 = int((left + self.width()) // TILE), int((top + self.height()) // TILE)
        n = 2 ** self._zoom
        drawn = 0
        for tx in range(tx0, tx1 + 1):
            for ty in range(ty0, ty1 + 1):
                if not (0 <= tx < n and 0 <= ty < n):
                    continue
                pm = self._get_tile(self._zoom, tx, ty)
                pos = QPointF(tx * TILE - left, ty * TILE - top)
                if pm is not None:
                    p.drawPixmap(int(pos.x()), int(pos.y()), pm)
                    drawn += 1
                else:
                    p.fillRect(QRectF(pos.x(), pos.y(), TILE, TILE), QColor("#141c2b"))
                    p.setPen(QPen(QColor("#1f2937"), 1))
                    p.drawRect(QRectF(pos.x(), pos.y(), TILE, TILE))

        if drawn == 0:
            p.setPen(QColor("#64748b"))
            p.setFont(QFont("Microsoft YaHei", 10))
            p.drawText(self.rect().adjusted(0, -18, 0, -18), Qt.AlignCenter,
                       "地图瓦片加载中…\n无网络时仍可点击选点（相对位置）")

        self._draw_overlays(p)
        p.end()

    def _draw_overlays(self, p: QPainter) -> None:
        if self._center is None:
            return
        # HOME
        if self._home:
            hs = self._screen(*self._home)
            if hs is not None:
                p.setPen(QPen(QColor("#22c55e"), 2))
                p.drawEllipse(hs, 5, 5)
                p.setFont(QFont("Consolas", 8))
                p.drawText(QPointF(hs.x() + 7, hs.y() + 4), "HOME")
        # TARGET + 连线
        if self._target and self._home:
            ts = self._screen(*self._target)
            hs = self._screen(*self._home)
            if ts is not None and hs is not None:
                p.setPen(QPen(QColor("#ef4444"), 2, Qt.DashLine))
                p.drawLine(hs, ts)
                p.setPen(QPen(QColor("#ef4444"), 2))
                p.drawLine(QPointF(ts.x() - 5, ts.y() - 5), QPointF(ts.x() + 5, ts.y() + 5))
                p.drawLine(QPointF(ts.x() - 5, ts.y() + 5), QPointF(ts.x() + 5, ts.y() - 5))
                p.drawText(QPointF(ts.x() + 8, ts.y() - 8), "TARGET")
        # 飞机
        if self._plane:
            ps = self._screen(*self._plane)
            if ps is not None:
                ang = math.radians(self._yaw)
                size = 9
                tri = QPolygonF([
                    QPointF(ps.x() + size * math.cos(ang), ps.y() - size * math.sin(ang)),
                    QPointF(ps.x() + size * math.cos(ang + 2.5), ps.y() - size * math.sin(ang + 2.5)),
                    QPointF(ps.x() + size * math.cos(ang - 2.5), ps.y() - size * math.sin(ang - 2.5)),
                ])
                p.setBrush(QColor("#f59e0b"))
                p.setPen(QPen(QColor("#fbbf24"), 1))
                p.drawPolygon(tri)
        # 比例尺
        mpp = tilemath.meters_per_pixel(self._center[0], self._zoom)
        target_px = 120.0
        raw_m = target_px * mpp
        nice = 10 ** math.floor(math.log10(max(1.0, raw_m)))
        for mult in (1, 2, 5, 10):
            if nice * mult >= raw_m:
                nice *= mult
                break
        bar_px = nice / mpp
        x0, y0 = 14, self.height() - 16
        p.setPen(QPen(QColor("#e2e8f0"), 2))
        p.drawLine(QPointF(x0, y0), QPointF(x0 + bar_px, y0))
        p.setFont(QFont("Consolas", 8))
        p.drawText(QPointF(x0 + bar_px + 6, y0 + 4), f"{nice:.0f} m")
        # 信息
        p.setPen(QColor("#94a3b8"))
        p.setFont(QFont("Consolas", 8))
        info = f"{self.provider['name']}  z{self._zoom}  {self._center[0]:.6f}, {self._center[1]:.6f}"
        p.drawText(QPointF(12, 16), info)
        p.setPen(QColor("#64748b"))
        p.drawText(QPointF(self.width() - 230, self.height() - 8), self.provider["attribution"] + "  (WGS84)")

    # ------------------------------------------------------------------
    # 交互
    # ------------------------------------------------------------------
    def wheelEvent(self, event) -> None:  # noqa: N802
        self.set_zoom(self._zoom + (1 if event.angleDelta().y() > 0 else -1))

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() != Qt.LeftButton:
            return
        self._drag_from = QPointF(event.pos())
        self._drag_center = self._center
        self._drag_dist = 0.0

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_from is None or self._drag_center is None:
            return
        delta = QPointF(event.pos()) - self._drag_from
        self._drag_dist = max(self._drag_dist, (delta.x() ** 2 + delta.y() ** 2) ** 0.5)
        if self._drag_dist < 4:
            return
        self.follow = False
        cx, cy = tilemath.lonlat_to_pixel(self._drag_center[0], self._drag_center[1], self._zoom)
        lat, lon = tilemath.pixel_to_lonlat(cx - delta.x(), cy - delta.y(), self._zoom)
        self._center = (lat, lon)
        self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._drag_from is None:
            return
        was_click = self._drag_dist < 4 and event.button() == Qt.LeftButton
        self._drag_from = None
        self._drag_center = None
        if was_click:
            lat, lon = self._screen_to_lonlat(QPointF(event.pos()))
            self.targetClicked.emit(lat, lon)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        self.recenter()


class MapView(QWidget):
    """瓦片地图 + 相对小地图双视图；对外统一 update_context / targetClicked。"""

    targetClicked = pyqtSignal(float, float)

    def __init__(self, cfg: Config, parent=None) -> None:
        super().__init__(parent)
        from app.ui.mission_ui import MiniMap  # 延迟导入避免循环

        self.tile = TileMap(cfg)
        self.mini = MiniMap()
        self.tabs = QTabWidget()
        self.tabs.addTab(self.tile, "瓦片地图")
        self.tabs.addTab(self.mini, "相对视图")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.tabs)
        for w in (self.tile, self.mini):
            w.targetClicked.connect(self._forward)

    def _forward(self, lat: float, lon: float) -> None:
        self.targetClicked.emit(lat, lon)

    def update_context(self, home, plane, yaw, target) -> None:
        self.tile.update_context(home, plane, yaw, target)
        self.mini.update_context(home, plane, yaw, target)

