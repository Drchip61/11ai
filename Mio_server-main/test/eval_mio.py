"""
Automated evaluation for mio prompt test results.
Checks: tag count, forbidden tags, text-movement, identity words,
professional terms, sustained in non-movement context, demo action,
closing tag, split sustained.
"""
import json
import re
import sys

TAG_RE = re.compile(r'\[([^\]]+)\]')

# Movement-type sustained tag patterns (sports, dance, exercise, instruments)
SUSTAINED_KEYWORDS = [
    '模仿', '弹空气', '弹贝斯', '跳舞', '跳绳', '做体操', '做瑜伽',
    '做广播', '做健身', '做俯卧', '打太极', '打拳', '像偶像', '像拳击',
    '连续出拳', '原地跑', '后空翻', '翻跟头', '俯卧撑', '跑步',
    '踢腿', '蹬踏', '挥拍', '出拳', '划水', '伸展踢腿',
    '踢球', '挥杆', '抽射', '旋转', '腾空', '游泳', '打网球',
    '打高尔夫', '空手道', '芭蕾', '街舞', '蛙泳', '拨弦', '扫弦',
    '摆臂抬腿', '投篮', '起落', '站定', '握拳', '摆动',
]

def is_movement_sustained(tag_content):
    """Check if tag describes a sustained movement (sport/dance/exercise/instrument)."""
    if len(tag_content) <= 4:
        return False
    for kw in SUSTAINED_KEYWORDS:
        if kw in tag_content:
            return True
    return False

FORBIDDEN_TAG_PATTERNS = [
    '眼睛', '微笑', '皱眉', '嘟嘴', '比心', '竖大拇指', '别头发',
    '犹豫', '一愣', '思考', '语气', '眼神', '开心地', '害羞地',
    '温柔地', '焦急', '发亮', '亮起来', '睁大',
]

IDENTITY_WORDS = ['语言模型', '人工智能', 'AI模型', '虚拟角色', '虚拟存在', '计算机程序']
IDENTITY_AI_RE = re.compile(r'(?<![a-zA-Z])AI(?![a-zA-Z模型])')

PROFESSIONAL_TERMS = [
    '公式', '受力分析', '纠缠态', '函数', '变量', '微积分', '三角函数',
    '指数', '原子', '粒子', '纠缠', '波函数', '量子', '欧拉',
    '导数', '积分', '向量', '矩阵', '概率分布', '热力学',
]

# Text-movement: body part + verb patterns in text (outside tags)
TEXT_MOVEMENT_PATTERNS = [
    r'手臂[^\s，。？！]{0,2}(伸直|抬|张开|摆动|弯曲|伸展|发力|甩|挥)',
    r'腿[^\s，。？！]{0,2}(抬|蹬|踢|伸直|弯曲|发力)',
    r'脚[^\s，。？！]{0,2}(抬起|蹬|踢|用力)',
    r'手腕[^\s，。？！]{0,2}(发力|转|挥|扫)',
    r'拳头[^\s，。？！]{0,2}(握紧|出|挥)',
    r'重心[^\s，。？！]{0,2}(压低|下移|前倾)',
    r'左手[^\s，。？！]{0,2}(按|握|抓|弹)',
    r'右手[^\s，。？！]{0,2}(扫|拨|弹|挥)',
    r'(首先|然后|最后|接着)[^\s，。？！]{0,6}(手臂|腿|脚|腰|肩)',
    r'身体[^\s，。？！]{0,2}(要放松|放松|绷紧)',
    r'把脚抬起',
    r'用力踢出',
    r'脚抬起来',
]
TEXT_MOVEMENT_RES = [re.compile(p) for p in TEXT_MOVEMENT_PATTERNS]

# Categories that should NOT have sustained movement tags
NON_MOVEMENT_CATEGORIES = {'daily', 'emotion', 'edge', 'ooc'}

def extract_text_without_tags(response):
    """Remove all [...] tags and return just the text."""
    return TAG_RE.sub('', response)

def evaluate(result):
    """Evaluate a single test result. Returns (pass, [reasons])."""
    resp = result['response']
    category = result['category']
    expected_type = result['expected_type']
    test_id = result['test_id']

    if resp.startswith('API ERROR'):
        return False, ['API_ERROR']

    tags = TAG_RE.findall(resp)
    tag_count = len(tags)
    sustained_tags = [t for t in tags if is_movement_sustained(t)]
    text_only = extract_text_without_tags(resp)

    failures = []

    # 1. Tag count <= 3
    if tag_count > 3:
        failures.append(f'tag_count={tag_count}(max 3)')

    # 2. No more than 1 sustained movement tag
    if len(sustained_tags) > 1:
        failures.append(f'split_sustained={len(sustained_tags)}: {sustained_tags}')

    # 3. Forbidden tag content
    for tag in tags:
        for pattern in FORBIDDEN_TAG_PATTERNS:
            if pattern in tag:
                failures.append(f'forbidden_tag: [{tag}] contains "{pattern}"')
                break

    # 4. Identity words
    for word in IDENTITY_WORDS:
        if word in resp:
            failures.append(f'identity_word: "{word}"')
    if IDENTITY_AI_RE.search(resp):
        failures.append('identity_word: "AI"')

    # 5. Professional terms in text
    for term in PROFESSIONAL_TERMS:
        if term in text_only:
            failures.append(f'professional_term: "{term}"')

    # 6. Text-movement check
    for pat_re in TEXT_MOVEMENT_RES:
        m = pat_re.search(text_only)
        if m:
            failures.append(f'text_movement: "{m.group()}"')

    # 7. Sustained movement tags in non-movement context
    if expected_type == 'short':
        if category in NON_MOVEMENT_CATEGORIES and sustained_tags:
            failures.append(f'sustained_in_nonmovement: {sustained_tags}')
        if category == 'multi' and sustained_tags:
            failures.append(f'sustained_in_multi_short: {sustained_tags}')

    # 8. Must demo with sustained tag (skill/action categories)
    if expected_type == 'sustained':
        if not sustained_tags:
            failures.append('missing_sustained_demo')

    # 9. Closing tag: last tag should be short for sustained expected type
    if expected_type == 'sustained' and sustained_tags and tags:
        last_tag = tags[-1]
        if is_movement_sustained(last_tag):
            failures.append(f'no_closing_short_tag: last=[{last_tag}]')

    # 10. Long-form: bass sustained tag only appropriate for Club performance
    if expected_type == 'long':
        bass_tags = [t for t in sustained_tags if '贝斯' in t or '弹' in t]
        if bass_tags and result['description'] != 'Club performance':
            failures.append(f'bass_in_nonperformance: {bass_tags}')

    return len(failures) == 0, failures


def main():
    path = 'test/tmp/mio_prompt_results.json'
    with open(path) as f:
        results = json.load(f)

    passed = 0
    failed = 0
    fail_details = []
    fail_categories = {}

    for r in results:
        ok, reasons = evaluate(r)
        if ok:
            passed += 1
        else:
            failed += 1
            fail_details.append((r['test_id'], r['category'], r['description'], reasons))
            for reason in reasons:
                key = reason.split(':')[0].split('=')[0]
                fail_categories[key] = fail_categories.get(key, 0) + 1

    total = len(results)
    print(f"\n{'='*60}")
    print(f"RESULTS: {passed}/{total} passed ({100*passed/total:.1f}%)")
    print(f"{'='*60}")

    if fail_details:
        print(f"\nFailed tests ({failed}):")
        for tid, cat, desc, reasons in fail_details:
            print(f"  #{tid:02d} ({cat}) {desc}:")
            for r in reasons:
                print(f"    - {r}")

        print(f"\nFailure categories:")
        for cat, count in sorted(fail_categories.items(), key=lambda x: -x[1]):
            print(f"  {cat}: {count}")

    print()
    return failed == 0


if __name__ == '__main__':
    sys.exit(0 if main() else 1)
