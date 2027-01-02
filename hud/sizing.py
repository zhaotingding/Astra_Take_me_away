"""Logical-to-pixel overlay sizing without changing pointer events or item tags."""
import math


def _finite_number(value):
    if isinstance(value,bool) or not isinstance(value,(int,float)):return None
    try:return float(value) if math.isfinite(value) else None
    except (OverflowError,ValueError):return None


def normalize_scale(value):
    """Validate the saved/user scale; screen fitting may subsequently go below .75."""
    value=_finite_number(value)
    return min(2.0,max(.75,value)) if value is not None else 1.0


def effective_scale(preferred,base_width,base_height,frame=None):
    """Fit the requested logical size into a valid monitor work area, if available."""
    scale=normalize_scale(preferred)
    work=frame.get('work') if isinstance(frame,dict) else None
    if not isinstance(work,(list,tuple)) or len(work)!=4:return scale
    values=[_finite_number(value) for value in work]
    if any(value is None for value in values):return scale
    left,top,right,bottom=values
    width,height=_finite_number(base_width),_finite_number(base_height)
    available_width,available_height=right-left,bottom-top
    if (width is None or height is None or width<=0 or height<=0
            or not math.isfinite(available_width) or not math.isfinite(available_height)
            or available_width<=0 or available_height<=0):return scale
    return min(scale,available_width/width,available_height/height)


def compute_drag_resize(state, x, y):
    """Project the pointer delta onto fixed aspect-ratio scaling for corners (nw/ne/sw/se) and sides (w/e)."""
    w, h = state['base']
    x0, y0 = state['pointer']
    dx, dy = x - x0, y - y0
    edge = state['corner']
    if edge == 'w':
        delta = -dx / w
    elif edge == 'e':
        delta = dx / w
    else:
        sx = -1 if 'w' in edge else 1
        sy = -1 if 'n' in edge else 1
        delta = (sx * dx * w + sy * dy * h) / (w * w + h * h)
    return normalize_scale(state['scale'] + delta)


def __getattr__(name):
    if name == 'ScaledCanvas':
        from tk_hud import ScaledCanvas
        return ScaledCanvas
    raise AttributeError(name)
