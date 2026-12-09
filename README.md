# 工作归档

电脑端管归档（导入、移动、标签），手机端只读查看与按需下载。  
文件放在坚果云「工作归档」；标签写在 `.archive/meta/`，随坚果云同步。

仓库：https://github.com/HanYiJie/work-archive

## Windows

需 Python 3.10+。

```bat
cd apps\windows
启动.bat
```

浏览器打开 `http://127.0.0.1:8766/`，点「一键连接坚果云」（优先 `D:\我的坚果云\工作归档`）。

## Android

```bat
cd apps\android
gradle assembleDebug
```

安装 `app/build/outputs/apk/debug/app-debug.apk`。  
可登录坚果云（应用密码）或局域网连电脑；点开才下载单文件。

## 目录约定

```text
工作归档/
  .archive/meta/     # 标签备注（勿删）
  <项目>/
    <年份或业务夹>/
      文件…
```

子夹/文件会继承母夹标签。手机端标签来自云端 meta 或电脑服务。
