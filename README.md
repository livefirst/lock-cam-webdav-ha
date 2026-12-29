# 门锁摄像头 WebDAV 实时备份（Home Assistant 集成）

独立的 Home Assistant 自定义集成：只读现有门锁摄像头实体的画面，按间隔抓拍并封装为短 MP4 片段，实时上传至 WebDAV（例如局域网 NAS）。

## 设计原则

- **不修改任何现有摄像头集成**（包括 `xtend_tuya` / Tuya），不改动设备本身设置。
- 仅通过 Home Assistant 标准的 `camera.async_get_image` 读取已有摄像头实体的 JPEG 画面。
- 不依赖外部容器、守护进程或第三方 Python 包；MP4 编码使用 HA 自带 `ffmpeg`。
- **仓库内不含任何个人信息**：摄像头实体 ID、WebDAV 地址、账号、密码均只在 HA 界面配置并保存在本地 `/config/.storage`。
- 内置受 HA 认证保护的只读回放代理（`/api/lock_cam_webdav/backup/{days,timeline,segment,sign}`），供 `qianniao-backup-player` 卡片按日期和时间轴连续回放并拖动定位，支持 HTTP Range；凭据不会下发到浏览器。

## 安装

1. 将 `custom_components/lock_cam_webdav` 复制到 Home Assistant 配置目录。
2. 重启 Home Assistant。
3. 设置 → 设备与服务 → 添加集成 → 搜索「门锁摄像头 WebDAV 实时备份」。
4. 第一步选择已有的门锁摄像头实体；第二步填写 WebDAV 地址、账号、密码及备份参数。
5. 在集成页面打开「WebDAV 实时备份」开关即可开始备份。

## 可调参数

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `capture_interval_unit` / `capture_interval_value` | 秒 / 4 | 抓拍频率，可选单位「秒」(4–3600) 或「分」(1–60)，覆盖 4 秒～60 分钟；相同画面自动跳过 |
| `capture_timeout` | 10 秒 | 单次抓拍超时 |
| `segment_seconds` | 30 秒 | 每段 MP4 的封装/上传周期 |
| `playback_fps` | 2 | 每帧复制份数（每段帧数 × 1 秒） |
| `retention_days` | 7 天 | 远端自动清理旧目录的天数 |
| `verify_ssl` | false | 是否校验 WebDAV HTTPS 证书 |

## 实体与服务

- `switch`：WebDAV 实时备份（运行时开关）
- `button`：立即上传当前备份片段、立即抓拍一帧
- `sensor`：备份状态（含帧数、最近抓拍、最近上传、段数、错误）
- 服务：`lock_cam_webdav.backup_now`、`lock_cam_webdav.capture_now`、`lock_cam_webdav.set_capture_interval`（字段 `unit`：秒/分，`value`：秒 4–3600 或 分 1–60，保存并立即生效）

## 远端目录结构

```
<webdav_folder>/YYYY-MM-DD/HHMMSS.mp4
```
