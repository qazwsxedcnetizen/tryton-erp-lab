# 建材采购与销售 · Tryton ERP 实施验收

在 Ubuntu 下用 Tryton 7.8 和 Proteus 搭建隔离沙箱。模拟一家建材门店采购 T600 防滑砖并向装修公司发货，检查单据、权限、库存和备份恢复。全部为模拟资料，使用 Tryton 的集成测试工具初始化公司和科目表。

## PostgreSQL 15 恢复演练

使用 Linux 容器的 Docker Compose v2，在仓库根目录运行。下面命令为 Bash 或 WSL。首次构建需联网。脚本固定使用 Compose 网络内的 db 服务、随机数据库名和一次性密码，数据库文件放在 tmpfs，端口不对宿主机开放。不要指向生产库。停止容器后本轮数据库和备份会消失。

~~~bash
export LAB_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_hex(24))')"
docker compose build --no-cache && docker compose up --no-build --exit-code-from audit
status=$?
docker compose down
unset LAB_PASSWORD
test "$status" -eq 0
~~~

1. 启用采购、销售和会计模块，采购 24 箱、发货 9 箱。验证采购员与销售员能够写本岗位草稿，跨岗位写入均被拒绝。
2. 使用 pg_dump -Fc 备份完整演练库，用 createdb 和 pg_restore 在独立数据库恢复。psql 执行 [moves.sql](moves.sql)，按移动 ID 比较来源、去向和数量。
3. 只在第一次恢复的副本内将 STO 入库和出库各增加一箱，再从原备份恢复到第三个库。程序要求定位两笔差异、原始库不变且最终副本与原始流水一致。任何一步失败，audit 容器以非零状态退出。

| 2026-12-23 本机演练 | 入 STO | 出 STO | 库存余额 | 和原库有差异的流水 |
| --- | ---: | ---: | ---: | ---: |
| 原库、首次恢复 | 24 | 9 | 15 | 0 |
| 故障副本 | 25 | 10 | 15 | 2 |
| 再次恢复 | 24 | 9 | 15 | 0 |

只核对余额会漏掉这次故障。此次差异为移动 274 和 276，其他环境的编号可能不同。核对范围限于已完成的库存移动，未遍历全部业务表。首次使用 15.18 客户端离线验证后，在 WSL Ubuntu 上完成在线无缓存构建。容器内从 Debian Bookworm 和 PyPI 下载依赖，客户端与服务端均为 PostgreSQL 15.20。采购、销售、跨岗写入拒绝、两次恢复及源库未变检查均通过。最终日志含 PASS second restore clean，audit 退出码为 0。

排障记录：首次使用 PostgreSQL 17 的 pg_restore 恢复到 15，服务端拒绝 transaction_timeout。Dockerfile 固定 Debian Bookworm 与 postgresql-client-15，使恢复工具和数据库主版本一致。保留命令的标准错误以便定位失败步骤。

## SQLite 从空库运行

在 Ubuntu 或 WSL 的 Ubuntu 中进入仓库，使用带 venv 的 Python（实测 Python 3.14）。每次运行自动创建独立临时目录，终端第一行会给出路径。仅在练习环境运行。

~~~bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python accept.py
~~~

## 业务验收清单

| 环节 | 操作和通过条件 |
| --- | --- |
| 初始化 | 启用采购、销售及依赖模块，建会计期间、商品类别和按箱销售的商品 |
| 采购 | 24 箱 × 55，确认金额 1320，执行收货和入库，采购单发货状态为 received |
| 销售 | 9 箱 × 80，确认金额 720，依次执行分配、拣货、打包和发货，销售单发货状态为 sent |
| 角色 | 切换到采购、销售用户，读取模型访问权限，逐一检查本岗建单允许、跨岗建单禁止 |
| 恢复 | 用 SQLite backup API 生成副本，恢复到新文件，执行完整性检查并逐行对比已完成的库存移动 |

完整收发流程由沙箱管理员执行。权限验收切换到采购和销售两个用户，分别向采购、销售模型发起创建草稿请求。两笔本岗请求保存成功，两笔跨岗请求捕获 AccessError，最后由管理员核对两种单据各有且仅有一张草稿。运行方式为本机 Proteus 直接调用 Tryton。

## 为什么只对结存还不够

在一次性恢复副本里，将存储区入库数量从 24 改为 25、出库从 9 改为 10。两次计算的结存都是 15 箱，SQLite 完整性检查也都通过。按移动 ID 对比数量，才能找到两条异常。程序使用未改动的备份重新恢复，再次校验所有已完成移动的 ID、来源库位、目标库位与数量。

这是模拟业务数据错误的故障注入。只对脚本新建的临时副本执行。复验时可查看下方 SQL 的结果，再将两笔数量变化与验收日志逐项对照。

## 复查库存

在程序输出的临时目录打开 lab.sqlite，再对 restore.sqlite 运行同一查询。预期库存为 15。实际执行记录见 [验收输出](acceptance.txt)。

~~~sql
SELECT SUM(CASE WHEN dst.code='STO' THEN m.quantity ELSE 0 END)
     - SUM(CASE WHEN src.code='STO' THEN m.quantity ELSE 0 END) AS balance
FROM stock_move m
JOIN stock_location src ON src.id=m.from_location
JOIN stock_location dst ON dst.id=m.to_location
WHERE m.state='done';
~~~

本例只有一种商品。供应商到收货区、收货区到存储区各有一笔移动，发货同样经过出货区。只计算 STO 库位的净流入，避免跨库位搬运重复计数。

## 故障复盘

首次配置销售用户时，按 Sale 查询用户组返回空记录。检查已安装模块的 sale.xml 后确认英文名称为 Sales，采购组为 Purchase。修正配置后从空库重跑，两组权限检查均通过。若程序停在权限步骤，先核对依赖版本、组名与用户所属公司。
