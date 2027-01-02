"""Load optional theme modules on their first use."""


def __getattr__(name):
    # 普通 import 让打包器收集依赖。首次读取后缓存模块本身，逐帧绘制不重复调用。
    if name == 'forest':
        import skin_forest as scene
    elif name == 'cosmos':
        import skin_cosmos as scene
    elif name == 'sky':
        import global_cosmos as scene
    else:
        raise AttributeError(name)
    globals()[name] = scene
    return scene
