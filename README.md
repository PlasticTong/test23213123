开发框架使用说明：https://bk.tencent.com/docs/markdown/ZH/PaaS/DevelopTools/BaseGuide/quickstart/python/python_preparations.md

## KMS 配置

本模板通过 `blueapps[kms]` 接入 KMS。PaaS 设置 `BKPAAS_KMS_ENABLED=true` 后，Web、Celery 和
`python manage.py` 入口会自动加载配置，业务代码仍通过环境变量读取。

`requirements.txt` 中的 `[kms]` 不能省略，否则不会安装解密依赖，开启 KMS 后应用启动失败。

不经过框架入口的独立脚本，需要在读取配置前调用：

```python
from blueapps.contrib.encrypt import decrypt_encrypted_environment

decrypt_encrypted_environment()
```
