# Career Hub 浏览器扩展（Edge / Chrome Manifest V3）

直接在你日常使用的 Edge / Chrome 里运行，无需 Playwright，共享所有招聘网站的登录态。

## 30 秒安装步骤（Edge / Chrome 通用）

1. 打开浏览器地址栏输入 `edge://extensions`（Chrome 为 `chrome://extensions`）。
2. 打开左侧或右上角的 **「开发人员模式」**。
3. 点击 **「加载解压缩的扩展」**，选择本项目的 `extension` 文件夹即可。

## 使用方式

1. 确保本机 Career Hub 正在运行（双击 `Start-Career-Hub.vbs` 或 `python run.py tray`）。
2. 在任意网申填写页（北森、Moka、各大厂官网），按 **`Alt+Q`** 或点击浏览器右上角 **Career Hub 网申助手** 图标 → 点 **「⚡ 一键智能填表」**：
   - 常规字段走本机规则瞬间填入（0 Token）；
   - 未识别字段自动走你配置的大模型（如 DeepSeek）做一次语义映射；
   - 只填写、不提交，简历 PDF 附件与验证码由你手动核对后提交。
3. 提交完网申后，点弹窗里的 **「✓ 登记为已投递」**，直接写入 Career Hub「投递追踪」并自动去重。
