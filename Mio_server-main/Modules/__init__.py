import os
import importlib


def load_function_map(base_path, base_module):
    function_map = {}

    # 遍历 base_path 文件夹中的子文件夹
    for root, dirs, files in os.walk(base_path):
        for dir_name in dirs:
            # 拼接模块路径
            module_path = f"{base_module}.{dir_name}"
            try:
                # 动态导入模块
                module = importlib.import_module(module_path)
                # 检查模块中是否有 `function_map`
                if hasattr(module, "function_map"):
                    function_map.update(getattr(module, "function_map"))
            except ModuleNotFoundError as e:
                print(f"Error importing {module_path}: {e}")
    return function_map


base_path = os.path.dirname(__file__)  # 当前模块路径
base_module = "Modules"  # 顶级模块名称
FUNCTION_MAP = load_function_map(base_path, base_module)

print(FUNCTION_MAP)


def get_function_class_by_name(func_name):
    return FUNCTION_MAP.get(func_name, FUNCTION_MAP["default"])
