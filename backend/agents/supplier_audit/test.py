
text_blocks = [(12,45,53,65,"hi",0,0),(12,32,53,65,"hello",0,0),(12,12,53,65,"你好",0,0)]
# 45   32  12
sorted_blocks = sorted(text_blocks, key=lambda b: b[1])
print(sorted_blocks)
l2 = (b[4].strip() for b in sorted_blocks if b[4].strip())
# print(list(l2))
page_text = "\n".join(l2)  # 将这里面元素通过"\n"拼接成一个字符串
print(page_text)