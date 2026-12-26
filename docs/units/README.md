# 文明 VI 单位状态图

182 个单位，按游戏中的取得方式、行动条件和结果回读整理。命令和回执见[单位查询、行动与确认](../cli/units.md)。间谍另见[间谍状态、换俘和历史回放](../cli/spies.md)。

## 图例

沿箭头读取状态变化，箭头上的文字说明触发条件。一次请求可能被拒绝，也可能已经送出但仍缺少结果证据。结果未知时按原请求复查，避免重复下令。

| 连线 | 含义 |
| --- | --- |
| 实线 → | 离线模拟已验证，或有单位页注明的实机对照。 |
| 虚线 ⇢ | 静态规则或引擎结算，实际变化取决于当前规则集与局面。 |
| 粗线 ⇒ | 证据不足，不能据此确认结果或归因。 |

截至 2026 年 12 月 26 日，图册有 3,627 个状态和 5,564 条转移。其中 3,972 条有离线模拟或实机证据，1,582 条来自规则和引擎结算，另有 [10 条转移缺少独立证据](#仍缺直接证据的转移)。

除命名外，独立测试局还核验了考古学家、海军统帅、大工程师、大作家、侦察兵、破城槌、防空炮、防空导弹车、导弹巡洋舰、核潜艇、航空母舰、喷气式战斗机、轰炸机和喷气式轰炸机的部分分支。测试使用原生调试器布置场景，实测范围见各页。各页列出相关安装包文件名及仓库中的实现或测试。

## 军事单位命名

用 `unit naming ID` 查本方单位的原名、显示名和许可。用 `unit name ID NAME` 提交新名。原名相同不重复下令。换名须重新取得原生许可。完整条件和回执见[命名与继承](../cli/units.md#命名与继承)。

按安装包中的 `FormationClass`，150 张图列出命名分支，含 107 个陆战单位、26 个海军单位、6 个空军单位和 11 个支援单位。其余 32 个平民单位不使用军事命名。武僧计入陆战，卑弥呼和总指挥归平民。摇滚乐队沿用[独立命令](UNIT_ROCK_BAND.md)。

命名实测覆盖 145 种，其中 133 种至少一次命名成功。这 133 种均未获再次改名许可。73 种实测升级后保留了自定义名。实测页记载样本回合、编号和结果。海盗与红死风暴的 5 种单位仅做规则核查和离线模拟。虚线保留其他条件路径。详见[实机对照](../cli/units.md#实机对照)。等级、晋升数和经验值都不能代替许可。

- [吸血鬼](UNIT_VAMPIRE.md)有即时命名标记，无法积累经验。其余单位没有这个标记。
- 《风云变幻》关闭了 9 种常规支援单位、末日机甲和预言者的经验获取。11 位战斗英雄、探险骑士、吸血鬼和丧尸也不靠常规经验晋升。情景另有脚本锁定[受损末日机甲](UNIT_CRIPPLED_GDR.md)和[海岸巡逻队](UNIT_PIRATES.md)的经验。
- `UnitUpgrades` 为这 150 个单位中的 100 个列出升级目标。原生升级可能越过中间兵种，也可能换成文明特色单位。实测中，[勇士](UNIT_WARRIOR.md)直接升为机械化步兵，[四段帆船](UNIT_QUADRIREME.md)直接升为战舰。合编须核实同型单位、目标编制和存活编号。升级或合编成功后，再按原始名称判断每个自定义名是否保留。原为默认名或读数不全时，继承结果未知。自定义名变为默认名时记为未保留。

## 按类别查找

- [首批单位](#首批单位)　001–085，共 85 个
- [文明与领袖特色单位](#文明与领袖特色单位)　086–143，共 58 个
- [可选模式](#可选模式)　144–160，共 17 个
- [情景专属](#情景专属)　161–182，共 22 个

## 首批单位

| 类别 | 单位 |
| --- | --- |
| 平民与专业单位 | 001 [开拓者](UNIT_SETTLER.md)　·　002 [建造者](UNIT_BUILDER.md)　·　003 [商人](UNIT_TRADER.md)　·　004 [考古学家](UNIT_ARCHAEOLOGIST.md)　·　005 [自然学家](UNIT_NATURALIST.md)　·　006 [摇滚乐队](UNIT_ROCK_BAND.md) |
| 宗教单位 | 007 [传教士](UNIT_MISSIONARY.md)　·　008 [使徒](UNIT_APOSTLE.md)　·　009 [审判官](UNIT_INQUISITOR.md)　·　010 [上师](UNIT_GURU.md)　·　011 [武僧](UNIT_WARRIOR_MONK.md) |
| 伟人 | 012 [大将军](UNIT_GREAT_GENERAL.md)　·　013 [海军统帅](UNIT_GREAT_ADMIRAL.md)　·　014 [大工程师](UNIT_GREAT_ENGINEER.md)　·　015 [大商人](UNIT_GREAT_MERCHANT.md)　·　016 [大预言家](UNIT_GREAT_PROPHET.md)　·　017 [大科学家](UNIT_GREAT_SCIENTIST.md)　·　018 [大作家](UNIT_GREAT_WRITER.md)　·　019 [大艺术家](UNIT_GREAT_ARTIST.md)　·　020 [大音乐家](UNIT_GREAT_MUSICIAN.md) |
| 侦察与近战 | 021 [侦察兵](UNIT_SCOUT.md)　·　022 [散兵](UNIT_SKIRMISHER.md)　·　023 [游骑兵](UNIT_RANGER.md)　·　024 [特种部队](UNIT_SPEC_OPS.md)　·　025 [勇士](UNIT_WARRIOR.md)　·　026 [剑客](UNIT_SWORDSMAN.md)　·　027 [披甲战士](UNIT_MAN_AT_ARMS.md)　·　028 [火枪手](UNIT_MUSKETMAN.md)　·　029 [线列步兵](UNIT_LINE_INFANTRY.md)　·　030 [步兵](UNIT_INFANTRY.md)　·　031 [机械化步兵](UNIT_MECHANIZED_INFANTRY.md) |
| 远程与攻城 | 032 [投石兵](UNIT_SLINGER.md)　·　033 [弓箭手](UNIT_ARCHER.md)　·　034 [弩手](UNIT_CROSSBOWMAN.md)　·　035 [野战加农炮](UNIT_FIELD_CANNON.md)　·　036 [机关枪队](UNIT_MACHINE_GUN.md)　·　037 [石弩](UNIT_CATAPULT.md)　·　038 [投石机](UNIT_TREBUCHET.md)　·　039 [射石炮](UNIT_BOMBARD.md)　·　040 [大炮](UNIT_ARTILLERY.md)　·　041 [火箭炮](UNIT_ROCKET_ARTILLERY.md) |
| 骑兵与抗骑兵 | 042 [骑手](UNIT_HORSEMAN.md)　·　043 [追猎者](UNIT_COURSER.md)　·　044 [骑兵](UNIT_CAVALRY.md)　·　045 [直升飞机](UNIT_HELICOPTER.md)　·　046 [重型战车](UNIT_HEAVY_CHARIOT.md)　·　047 [骑士](UNIT_KNIGHT.md)　·　048 [胸甲骑兵](UNIT_CUIRASSIER.md)　·　049 [坦克](UNIT_TANK.md)　·　050 [现代坦克](UNIT_MODERN_ARMOR.md)　·　051 [枪兵](UNIT_SPEARMAN.md)　·　052 [长矛兵](UNIT_PIKEMAN.md)　·　053 [枪刺与射击方阵](UNIT_PIKE_AND_SHOT.md)　·　054 [反坦克组](UNIT_AT_CREW.md)　·　055 [现代反坦克组](UNIT_MODERN_AT.md) |
| 支援与末日机甲 | 056 [军事工程师](UNIT_MILITARY_ENGINEER.md)　·　057 [破城槌](UNIT_BATTERING_RAM.md)　·　058 [攻城塔](UNIT_SIEGE_TOWER.md)　·　059 [医疗兵](UNIT_MEDIC.md)　·　060 [补给车队](UNIT_SUPPLY_CONVOY.md)　·　061 [观测气球](UNIT_OBSERVATION_BALLOON.md)　·　062 [无人机](UNIT_DRONE.md)　·　063 [防空炮](UNIT_ANTIAIR_GUN.md)　·　064 [防空导弹车](UNIT_MOBILE_SAM.md)　·　065 [末日机甲](UNIT_GIANT_DEATH_ROBOT.md) |
| 海军 | 066 [桨帆船](UNIT_GALLEY.md)　·　067 [轻快帆船](UNIT_CARAVEL.md)　·　068 [装甲舰](UNIT_IRONCLAD.md)　·　069 [驱逐舰](UNIT_DESTROYER.md)　·　070 [四段帆船](UNIT_QUADRIREME.md)　·　071 [护卫舰](UNIT_FRIGATE.md)　·　072 [战舰](UNIT_BATTLESHIP.md)　·　073 [导弹巡洋舰](UNIT_MISSILE_CRUISER.md)　·　074 [私掠船](UNIT_PRIVATEER.md)　·　075 [潜艇](UNIT_SUBMARINE.md)　·　076 [核潜艇](UNIT_NUCLEAR_SUBMARINE.md)　·　077 [航空母舰](UNIT_AIRCRAFT_CARRIER.md) |
| 空军 | 078 [双翼机](UNIT_BIPLANE.md)　·　079 [战斗机](UNIT_FIGHTER.md)　·　080 [喷气式战斗机](UNIT_JET_FIGHTER.md)　·　081 [轰炸机](UNIT_BOMBER.md)　·　082 [喷气式轰炸机](UNIT_JET_BOMBER.md) |
| 城邦与蛮族 | 083 [尼杭战士](UNIT_LAHORE_NIHANG.md)　·　084 [蛮族骑手](UNIT_BARBARIAN_HORSEMAN.md)　·　085 [蛮族弓骑手](UNIT_BARBARIAN_HORSE_ARCHER.md) |

## 文明与领袖特色单位

| 类别 | 单位 |
| --- | --- |
| 苏美尔 | 086 [战车](UNIT_SUMERIAN_WAR_CART.md) |
| 挪威 · 哈拉尔德·哈德拉达（北境王） | 087 [维京长船](UNIT_NORWEGIAN_LONGSHIP.md) |
| 希腊 | 088 [重装步兵](UNIT_GREEK_HOPLITE.md) |
| 斯基泰 | 089 [萨卡弓骑手](UNIT_SCYTHIAN_HORSE_ARCHER.md) |
| 罗马 | 090 [罗马军团](UNIT_ROMAN_LEGION.md) |
| 刚果 | 091 [奥姆本巴](UNIT_KONGO_SHIELD_BEARER.md) |
| 埃及 | 092 [世袭贵族战车射手](UNIT_EGYPTIAN_CHARIOT_ARCHER.md) |
| 日本 | 093 [武士](UNIT_JAPANESE_SAMURAI.md) |
| 挪威 | 094 [狂暴武士](UNIT_NORWEGIAN_BERSERKER.md) |
| 印度 | 095 [战象](UNIT_INDIAN_VARU.md) |
| 阿拉伯 | 096 [奴隶兵](UNIT_ARABIAN_MAMLUK.md) |
| 中国 | 097 [虎蹲炮](UNIT_CHINESE_CROUCHING_TIGER.md) |
| 西班牙 | 098 [征服者](UNIT_SPANISH_CONQUISTADOR.md) |
| 英国 | 099 [海猎犬](UNIT_ENGLISH_SEADOG.md) |
| 俄罗斯 | 100 [哥萨克骑兵](UNIT_RUSSIAN_COSSACK.md) |
| 英国 · 维多利亚（帝国时代） | 101 [红衫军](UNIT_ENGLISH_REDCOAT.md) |
| 法国 | 102 [帝国卫队](UNIT_FRENCH_GARDE_IMPERIALE.md) |
| 美国 · 泰迪·罗斯福（莽骑兵） | 103 [莽骑兵](UNIT_AMERICAN_ROUGH_RIDER.md) |
| 巴西 | 104 [米纳斯吉拉斯](UNIT_BRAZILIAN_MINAS_GERAES.md) |
| 德国 | 105 [U型潜水艇](UNIT_GERMAN_UBOAT.md) |
| 美国 | 106 [P-51战斗机](UNIT_AMERICAN_P51.md) |
| 澳大利亚 | 107 [矿工军团](UNIT_DIGGER.md) |
| 阿兹特克 | 108 [雄鹰战士](UNIT_AZTEC_EAGLE_WARRIOR.md) |
| 巴比伦 | 109 [主力军团](UNIT_BABYLONIAN_SABUM_KIBITTUM.md) |
| 拜占庭 | 110 [火战船](UNIT_BYZANTINE_DROMON.md) |
| 拜占庭 · 巴兹尔二世 | 111 [甲胄骑兵](UNIT_BYZANTINE_TAGMA.md) |
| 高卢 | 112 [高卢枪佣兵](UNIT_GAUL_GAESATAE.md) |
| 埃塞俄比亚 | 113 [奥罗莫骑兵](UNIT_ETHIOPIAN_OROMO_CAVALRY.md) |
| 祖鲁 | 114 [班图武士](UNIT_ZULU_IMPI.md) |
| 朝鲜 | 115 [火车](UNIT_KOREAN_HWACHA.md) |
| 苏格兰 | 116 [高地军团](UNIT_SCOTTISH_HIGHLANDER.md) |
| 荷兰 | 117 [七省级护卫舰](UNIT_DE_ZEVEN_PROVINCIEN.md) |
| 蒙古 | 118 [怯薛歹](UNIT_MONGOLIAN_KESHIG.md) |
| 格鲁吉亚 | 119 [赫雷苏维季战士](UNIT_GEORGIAN_KHEVSURETI.md) |
| 马普切 | 120 [装甲突袭骑兵](UNIT_MAPUCHE_MALON_RAIDER.md) |
| 克里 | 121 [奥克奇塔乌](UNIT_CREE_OKIHTCITAW.md) |
| 加拿大 | 122 [皇家骑警](UNIT_CANADA_MOUNTIE.md) |
| 匈牙利 · 匈雅提·马加什 | 123 [黑军](UNIT_HUNGARY_BLACK_ARMY.md) |
| 匈牙利 | 124 [骠骑兵](UNIT_HUNGARY_HUSZAR.md) |
| 印加 | 125 [瓦剌卡战士](UNIT_INCA_WARAKAQ.md) |
| 马里 | 126 [曼德卡鲁骑兵](UNIT_MALI_MANDEKALU_CAVALRY.md) |
| 毛利 | 127 [托阿勇士](UNIT_MAORI_TOA.md) |
| 奥斯曼 | 128 [巴巴里海盗](UNIT_OTTOMAN_BARBARY_CORSAIR.md) |
| 腓尼基 | 129 [双层桨座战船](UNIT_PHOENICIA_BIREME.md) |
| 奥斯曼 · 苏莱曼一世（立法者） | 130 [苏丹亲兵](UNIT_SULEIMAN_JANISSARY.md) |
| 瑞典 | 131 [卡洛林步兵](UNIT_SWEDEN_CAROLEAN.md) |
| 玛雅 | 132 [投枪手](UNIT_MAYAN_HULCHE.md) |
| 大哥伦比亚 | 133 [总指挥](UNIT_COMANDANTE_GENERAL.md)　·　134 [牛仔骑兵](UNIT_COLOMBIAN_LLANERO.md) |
| 印度尼西亚 | 135 [戎克船](UNIT_INDONESIAN_JONG.md) |
| 高棉 | 136 [高棉战象](UNIT_KHMER_DOMREY.md) |
| 越南 | 137 [象兵](UNIT_VIETNAMESE_VOI_CHIEN.md) |
| 马其顿 | 138 [持盾护卫](UNIT_MACEDONIAN_HYPASPIST.md) |
| 马其顿 · 亚历山大 | 139 [伙友骑兵](UNIT_MACEDONIAN_HETAIROI.md) |
| 波斯 | 140 [长生军](UNIT_PERSIAN_IMMORTAL.md) |
| 努比亚 | 141 [皮塔提弓箭手](UNIT_NUBIAN_PITATI.md) |
| 波兰 | 142 [翼骑兵](UNIT_POLISH_HUSSAR.md) |
| 葡萄牙 | 143 [克拉克帆船](UNIT_PORTUGUESE_NAU.md) |

## 可选模式

| 类别 | 单位 |
| --- | --- |
| 英雄与传奇 | 144 [阿南西](UNIT_HERO_ANANSI.md)　·　145 [亚瑟](UNIT_HERO_ARTHUR.md)　·　146 [贝奥武夫](UNIT_HERO_BEOWULF.md)　·　147 [赫丘利](UNIT_HERO_HERCULES.md)　·　148 [希波吕忒](UNIT_HERO_HIPPOLYTA.md)　·　149 [乌纳普与斯巴兰克](UNIT_HERO_HUNAHPU.md)　·　150 [毛伊](UNIT_HERO_MAUI.md)　·　151 [花木兰](UNIT_HERO_MULAN.md)　·　152 [奥亚](UNIT_HERO_OYA.md)　·　153 [辛巴达](UNIT_HERO_SINBAD.md)　·　154 [孙悟空](UNIT_HERO_WUKONG.md)　·　155 [卑弥呼](UNIT_HERO_HIMIKO.md)　·　156 [探险骑士](UNIT_QUESTING_KNIGHT.md) |
| 秘密结社 | 157 [吸血鬼](UNIT_VAMPIRE.md)　·　158 [邪教徒](UNIT_CULTIST.md) |
| 天启 | 159 [预言者](UNIT_SOOTHSAYER.md) |
| 丧尸围城 | 160 [丧尸](UNIT_MODE_ZOMBIE.md) |

## 情景专属

| 类别 | 单位 |
| --- | --- |
| 澳大利亚 | 161 [探险家](UNIT_EXPLORER.md)　·　162 [采矿者](UNIT_PROSPECTOR.md)　·　163 [放牧人](UNIT_GRAZIER.md)　·　164 [农民](UNIT_FARMER.md)　·　165 [渔民](UNIT_FISHER.md) |
| 黑死病 | 166 [学者](UNIT_SCHOLAR.md)　·　167 [瘟疫医生](UNIT_PLAGUE_DOCTOR.md)　·　168 [鞭笞者](UNIT_FLAGELLANT.md)　·　169 [条顿骑士](UNIT_TEUTONIC_KNIGHT.md) |
| 红死风暴 | 170 [受损末日机甲](UNIT_CRIPPLED_GDR.md) |
| 印度尼西亚与高棉 | 171 [祭司](UNIT_PRIEST.md)　·　172 [僧侣](UNIT_MONK.md) |
| 努比亚 | 173 [女祭司](UNIT_HIGH_PRIESTESS.md)　·　174 [麦迪亚卫士](UNIT_MEDJAY.md) |
| 海盗 | 175 [单桅帆船](UNIT_SLOOP.md)　·　176 [前桅横帆双桅船](UNIT_BRIGANTINE.md)　·　177 [加利恩帆船](UNIT_GALLEON.md)　·　178 [海岸巡逻队](UNIT_PIRATES.md) |
| 波兰 | 179 [苏丹亲兵](UNIT_OTTOMAN_JANISSARY.md) |
| 维京人 | 180 [维京侍卫](UNIT_HUSCARL.md)　·　181 [骑师](UNIT_FRANKISH_CABALLARII.md)　·　182 [伊比利亚雇佣兵](UNIT_MOORISH_FARFANES.md) |

## 仍缺直接证据的转移

以下 6 种单位的粗线均标为「引擎未提供独立证据」。它们限定了可以确认的细节，动作本身和实际结果可能已有回执。其他单位也可能有无法精确归因的收益或尚未观察到的长期效果，详见各页的确认边界。

| 单位 | 尚不能确认 |
| --- | --- |
| [大作家](UNIT_GREAT_WRITER.md) | 多部作品的固定顺序 |
| [破城槌](UNIT_BATTERING_RAM.md) | 战斗总墙伤中的单台贡献，城防事件中的单台贡献 |
| [防空炮](UNIT_ANTIAIR_GUN.md) | 逐台伤害份额 |
| [防空导弹车](UNIT_MOBILE_SAM.md) | 默认提示中的车辆身份，逐格覆盖清单 |
| [导弹巡洋舰](UNIT_MISSILE_CRUISER.md) | 仅有总损伤时的本舰份额，角色与总伤均缺时的本舰输出 |
| [航空母舰](UNIT_AIRCRAFT_CARRIER.md) | 随舰移除后的逐机死因，仅同回合损失的因果关系 |
