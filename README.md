# 工作归档

电脑端管归档（导入、移动、标签），手机端只读查看与按需下载。  
文件放在坚果云「工作归档」；标签写在 `.archive/meta/`，随坚果云同步。

仓库：https://github.com/HanYiJie/work-archive

## 安装包

见 [`release/`](release/)：

| 文件 | 说明 |
|------|------|
| `工作归档-android-0.9.3.apk` | Android |
| `工作归档-windows-0.9.1.zip` | Windows（解压后双击 `启动.bat`，需 Python 3.10+） |

## 从源码运行

**Windows**

```bat
cd apps\windows
启动.bat
```

打开 `http://127.0.0.1:8766/`，点「一键连接坚果云」。

**Android**

```bat
cd apps\android
gradlew assembleDebug
```

## 说明

- 手机可登录坚果云（应用密码）或局域网连电脑；点开才下单文件  
- 子夹/文件继承母夹标签  
- 「导入模版文件」下导入会扫描前 5 行偏角/磁偏角并推荐打标签（需确认）  
- 常见归档路径：`D:\我的坚果云\工作归档`
