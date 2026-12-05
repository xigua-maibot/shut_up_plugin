import re
import time
from typing import List, Tuple, Type, Dict, Optional, Any

from src.plugin_system import (
    BasePlugin,
    register_plugin,
    BaseCommand,
    BaseEventHandler,
    ComponentInfo,
    ConfigField,
    EventType,
    MaiMessages,
)
from src.common.logger import get_logger

logger = get_logger("shut_up_plugin")


# --- 闭嘴状态管理 ---
class ShutUpState:
    """管理各群聊的闭嘴状态"""

    # stream_id -> 解除时间戳
    _shut_up_until: Dict[str, float] = {}

    @classmethod
    def is_shut_up(cls, stream_id: str) -> bool:
        """检查指定群聊是否处于闭嘴状态"""
        until = cls._shut_up_until.get(stream_id)
        if until is None:
            return False
        if time.time() >= until:
            # 已过期，自动解除
            del cls._shut_up_until[stream_id]
            logger.info(f"群 {stream_id} 闭嘴时间已到，自动解除")
            return False
        return True

    @classmethod
    def set_shut_up(cls, stream_id: str, duration_seconds: float) -> None:
        """设置指定群聊的闭嘴状态"""
        cls._shut_up_until[stream_id] = time.time() + duration_seconds
        logger.info(f"群 {stream_id} 已闭嘴 {duration_seconds} 秒")

    @classmethod
    def cancel_shut_up(cls, stream_id: str) -> bool:
        """解除指定群聊的闭嘴状态"""
        if stream_id in cls._shut_up_until:
            del cls._shut_up_until[stream_id]
            logger.info(f"群 {stream_id} 闭嘴已解除")
            return True
        return False

    @classmethod
    def get_remaining_seconds(cls, stream_id: str) -> float:
        """获取剩余闭嘴秒数"""
        until = cls._shut_up_until.get(stream_id)
        if until is None:
            return 0.0
        remaining = until - time.time()
        return max(0.0, remaining)


# --- 事件处理器：拦截消息 ---
class ShutUpEventHandler(BaseEventHandler):
    """
    在麦麦准备回复时检查是否处于闭嘴状态，如果是则拦截回复。
    """
    handler_name = "shut_up_handler"
    handler_description = "当群聊处于闭嘴状态时，拦截麦麦的消息处理"
    event_type = EventType.ON_PLAN
    weight = 99999  # 高优先级，优先于其他处理器
    intercept_message = True

    async def execute(self, message: MaiMessages) -> Tuple[bool, bool, Optional[str], None, None]:
        if message is None:
            return True, True, None, None, None

        stream_id = message.stream_id
        if not stream_id:
            return True, True, None, None, None

        if ShutUpState.is_shut_up(stream_id):
            remaining = ShutUpState.get_remaining_seconds(stream_id)
            minutes = int(remaining // 60)
            seconds = int(remaining % 60)
            logger.info(
                f"群 {stream_id} 处于闭嘴状态，拦截消息处理（剩余 {minutes}分{seconds}秒）"
            )
            # 返回 (成功, 不继续处理, 原因, None, None)
            return True, False, "麦麦正在闭嘴中", None, None

        return True, True, None, None, None


# --- 命令：麦麦闭嘴 ---
class ShutUpCommand(BaseCommand):
    """
    检测 '麦麦闭嘴' 命令，让麦麦在指定群聊中停止回复。
    """
    command_name = "shut_up"
    command_description = "让麦麦闭嘴，停止回复本群消息一段时间"
    # 匹配: 麦麦闭嘴 / 麦麦闭嘴5分钟 / 麦麦闭嘴 10 分钟 / 麦麦闭嘴30s
    command_pattern = r"^(?:麦麦闭嘴|maimai闭嘴)(?:\s*(\d+)\s*(?:分钟|min|m|秒|s)?)?$"
    intercept_message = True

    def _get_stream_id(self) -> Optional[str]:
        """获取当前聊天的 stream_id"""
        if self.message and self.message.chat_stream:
            return self.message.chat_stream.stream_id
        return None

    def _get_user_id(self) -> Optional[str]:
        """获取发送者的 QQ 号"""
        if self.message and self.message.message_info and self.message.message_info.user_info:
            return str(self.message.message_info.user_info.user_id)
        return None

    def _is_group_admin(self) -> bool:
        """检查发送者是否是群管理员"""
        if self.message and self.message.message_info:
            # 检查是否有群信息且是管理员
            group_info = self.message.message_info.group_info
            if group_info:
                # 检查 sender 角色
                sender_role = getattr(self.message.message_info, "sender", None)
                if sender_role:
                    role = getattr(sender_role, "role", "")
                    if role in ("admin", "owner"):
                        return True
            # 检查配置中的管理员列表
            admin_ids = self.get_config("settings.admin_qq_ids", [])
            user_id = self._get_user_id()
            if user_id and str(user_id) in [str(uid) for uid in admin_ids]:
                return True
        return False

    def _is_authorized(self) -> bool:
        """检查发送者是否有权限执行闭嘴命令"""
        user_id = self._get_user_id()
        if not user_id:
            return False

        # 检查是否是特定的 QQ 号
        special_qq = self.get_config("settings.special_qq_id", "3668520264")
        if str(user_id) == str(special_qq):
            return True

        # 检查是否是群管理员
        if self._is_group_admin():
            return True

        # 检查配置中的授权 QQ 列表
        authorized_qqs = self.get_config("settings.authorized_qq_ids", [])
        if str(user_id) in [str(qq) for qq in authorized_qqs]:
            return True

        return False

    async def execute(self) -> Tuple[bool, str, bool]:
        """执行闭嘴命令"""
        stream_id = self._get_stream_id()
        if not stream_id:
            return False, "无法获取当前聊天ID", True

        # 权限检查
        if not self._is_authorized():
            user_id = self._get_user_id()
            logger.warning(f"用户 {user_id} 无权执行闭嘴命令")
            return False, "你没有权限让麦麦闭嘴哦~", True

        # 解析时长参数
        raw_message = self.message.raw_message.strip() if self.message else ""
        match = re.match(self.command_pattern, raw_message)

        default_minutes = self.get_config("settings.default_duration_minutes", 5)
        duration_minutes = default_minutes

        if match and match.group(1):
            num = int(match.group(1))
            # 判断单位是分钟还是秒
            unit_part = raw_message[match.end(1):].strip() if match.end(1) < len(raw_message) else ""
            if unit_part in ("秒", "s"):
                duration_minutes = num / 60.0
            else:
                duration_minutes = float(num)

        duration_seconds = duration_minutes * 60

        # 如果当前已经在闭嘴状态，则解除（可打断）
        if ShutUpState.is_shut_up(stream_id):
            ShutUpState.cancel_shut_up(stream_id)
            await self.send_text("麦麦已经闭嘴啦，现在解除了~")
            return True, f"已解除闭嘴状态", True

        # 设置闭嘴状态
        ShutUpState.set_shut_up(stream_id, duration_seconds)

        minutes = int(duration_minutes)
        if minutes < 1:
            seconds = int(duration_seconds)
            await self.send_text(f"好的，麦麦闭嘴 {seconds} 秒...")
        else:
            await self.send_text(f"好的，麦麦闭嘴 {minutes} 分钟...")

        return True, f"已设置闭嘴 {duration_minutes} 分钟", True


# --- 命令：解除闭嘴 ---
class ShutUpCancelCommand(BaseCommand):
    """
    检测 '麦麦说话' 命令，解除闭嘴状态。
    """
    command_name = "shut_up_cancel"
    command_description = "解除麦麦的闭嘴状态"
    command_pattern = r"^(?:麦麦说话|maimai说话|解除闭嘴)$"
    intercept_message = True

    def _get_stream_id(self) -> Optional[str]:
        if self.message and self.message.chat_stream:
            return self.message.chat_stream.stream_id
        return None

    def _get_user_id(self) -> Optional[str]:
        if self.message and self.message.message_info and self.message.message_info.user_info:
            return str(self.message.message_info.user_info.user_id)
        return None

    def _is_authorized(self) -> bool:
        """检查发送者是否有权限解除闭嘴"""
        user_id = self._get_user_id()
        if not user_id:
            return False

        # 特定 QQ 号
        special_qq = self.get_config("settings.special_qq_id", "3668520264")
        if str(user_id) == str(special_qq):
            return True

        # 授权 QQ 列表
        authorized_qqs = self.get_config("settings.authorized_qq_ids", [])
        if str(user_id) in [str(qq) for qq in authorized_qqs]:
            return True

        # 群管理员
        if self.message and self.message.message_info:
            sender = getattr(self.message.message_info, "sender", None)
            if sender:
                role = getattr(sender, "role", "")
                if role in ("admin", "owner"):
                    return True
            admin_ids = self.get_config("settings.admin_qq_ids", [])
            if str(user_id) in [str(uid) for uid in admin_ids]:
                return True

        return False

    async def execute(self) -> Tuple[bool, str, bool]:
        stream_id = self._get_stream_id()
        if not stream_id:
            return False, "无法获取当前聊天ID", True

        if not self._is_authorized():
            return False, "你没有权限让麦麦说话哦~", True

        if ShutUpState.cancel_shut_up(stream_id):
            await self.send_text("麦麦回来啦！可以继续聊天了~")
            return True, "已解除闭嘴状态", True
        else:
            await self.send_text("麦麦没有在闭嘴呀~")
            return True, "当前不在闭嘴状态", True


# --- 插件注册 ---
@register_plugin
class ShutUpPlugin(BasePlugin):
    """
    闭嘴插件 - 让麦麦在指定群聊中暂时停止回复消息。
    管理员或指定QQ号可以说"麦麦闭嘴"来让麦麦停止回复，支持自定义时长，可打断。
    """
    plugin_name: str = "shut_up_plugin"
    enable_plugin: bool = True
    dependencies: List[str] = []
    python_dependencies: List = []
    config_file_name: str = "config.toml"

    config_schema: dict = {
        "plugin": {
            "name": ConfigField(type=str, default="shut_up_plugin", description="插件名称", disabled=True),
            "version": ConfigField(type=str, default="1.0.0", description="插件版本", disabled=True),
            "config_version": ConfigField(type=str, default="1.0.0", description="配置文件版本", disabled=True),
            "enabled": ConfigField(type=bool, default=True, description="是否启用插件", label="启用插件"),
        },
        "settings": {
            "special_qq_id": ConfigField(
                type=str,
                default="3668520264",
                description="特殊权限QQ号，该QQ号可以执行闭嘴命令",
                label="特殊权限QQ号",
                input_type="text"
            ),
            "authorized_qq_ids": ConfigField(
                type=list,
                default=[],
                description="额外授权可以执行闭嘴命令的QQ号列表",
                label="授权QQ号列表",
                input_type="list"
            ),
            "admin_qq_ids": ConfigField(
                type=list,
                default=[],
                description="管理员QQ号列表（群管理员自动有权限，此处为额外管理员）",
                label="管理员QQ号列表",
                input_type="list"
            ),
            "default_duration_minutes": ConfigField(
                type=int,
                default=5,
                description="默认闭嘴时长（分钟）",
                label="默认闭嘴时长(分钟)",
                input_type="number"
            ),
        },
    }

    @classmethod
    def get_components(cls) -> List[ComponentInfo]:
        """返回插件包含的组件列表"""
        return [
            ComponentInfo(
                component_type="command",
                component_class=ShutUpCommand,
            ),
            ComponentInfo(
                component_type="command",
                component_class=ShutUpCancelCommand,
            ),
            ComponentInfo(
                component_type="event_handler",
                component_class=ShutUpEventHandler,
            ),
        ]
