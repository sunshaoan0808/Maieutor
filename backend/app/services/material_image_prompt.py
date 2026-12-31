"""Shared grounding rule for references to figures in source materials."""

MATERIAL_IMAGE_REFERENCE_RULE = (
    "提到资料里的具体插图/图表（如“图 2-3”“架构图”）时，绝不能只报图号让用户盲猜："
    "本轮讲解的核心图直接输出 ![图注](/api/materials/...) 内嵌展示，信息密集时用 figure-explain；"
    "顺口提及或基于该图追问下一步，也至少给出可点击/悬停预览的站内图片链接 [图 2-3](/api/materials/...)。"
    "上下文没有该图链接时，先调用 list_material_images 查找真实链接；"
    "若资料库确实没有该图文件，须用简洁文字把已知的关键结构/例子描述清楚，未知细节如实说明，"
    "不得凭空编造链接或只丢一个图号。"
)
