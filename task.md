# Task: 实现火山知识视频兼容 Proxy 服务（MVP）

## 背景
我们需要一个轻量级 Proxy 服务，对外完全兼容火山方舟 Knowledge Video API，下游客户端可以按官方文档方式对接。  
Proxy 内部使用我们自己的火山 Key 转发请求，并支持 Session 级别的分享。

## 参考文档
- 火山官方文档：https://ark.volcengine.com/region:cn-beijing/docs/knowledge-video-api-guide
- 核心概念：Session + Event + SSE

## 核心要求
1. **协议必须兼容火山**，路径、请求体、响应体、事件类型尽量保持一致。
2. 先只实现火山引擎转发版本。
3. 下游使用我们签发的 API Key 调用。
4. 支持 SSE 透传。
5. 支持按 Session 生成分享 Token（至少支持 view 权限）。

## 需要实现的接口

### 1. 创建会话
```
POST /sessions
Authorization: Bearer <下游Key>
```
- 转发到火山 `POST /sessions`
- 保存我们自己的 session_id 与火山 session_id 的映射
- 返回格式与火山保持一致

### 2. 提交消息
```
POST /sessions/{session_id}/events
Authorization: Bearer <下游Key>
```
- 根据映射找到火山 session_id 后转发

### 3. SSE 实时流
```
GET /sessions/{session_id}/events/stream
Authorization: Bearer <下游Key>
Accept: text/event-stream
```
- 透传火山的 SSE 流
- 支持使用分享 Token 访问

### 4. 查询历史消息（可选但推荐）
```
GET /sessions/{session_id}/events
```

### 5. 分享功能
```
POST /sessions/{session_id}/share
```
生成分享 Token，支持 `view` 和 `interact` 两种权限。

## 技术要求
- 推荐使用 Python + FastAPI（或 Go）
- 需要持久化 Session 映射（SQLite / PostgreSQL 均可）
- 火山 Key 通过环境变量配置，绝不能返回给下游
- 做好基础日志
- 提供清晰的 README，说明如何启动和配置

## 下游对接方式（必须保证可用）
下游只需：
1. 把 Base URL 换成我们的服务地址
2. 使用我们签发的 Key
3. 按火山官方文档的方式调用即可

## 验收标准
- [ ] 可以用下游 Key 成功创建 Session
- [ ] 可以提交 user.message 并被转发到火山
- [ ] SSE 能正常收到火山的进度事件
- [ ] 可以生成分享 Token，并通过分享 Token 观看 SSE
- [ ] 火山 Key 不会泄露给下游
- [ ] 有基本的错误处理（401、404 等）

## 交付物
1. 完整可运行的代码
2. README.md（启动方式、环境变量、如何生成下游 Key）
3. 简单的测试说明或示例请求

请按以上要求实现，优先保证协议兼容性和核心流程可用。
