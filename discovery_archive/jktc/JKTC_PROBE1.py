"""JKTC gap probe 1 (push-triggered workflow jktc_probe.yml on branch jktc-build): first reachability pass for the gas / LNG /
hydro gaps of China, Japan, South Korea and Taiwan. Results: discovery_archive/results/jktc/p1/."""
import os
import sys
from urllib.parse import quote

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from jktc_probe_common import run  # noqa: E402

F = r"\.(xlsx?|csv|pdf|zip)(\?|$)"
T = [
    # ---- Japan: METI gas statistics, electric power tables, customs by country, e-Stat, dams
    dict(name="jp_meti_gas_index", url="https://www.enecho.meti.go.jp/statistics/gas/ga001/", links=r"ga001|xls|pdf|results"),
    dict(name="jp_meti_gas_results", url="https://www.enecho.meti.go.jp/statistics/gas/ga001/results.html", links=F, maxlinks=120),
    dict(name="jp_meti_gas_top", url="https://www.enecho.meti.go.jp/statistics/gas/", links=r"gas|xls"),
    dict(name="jp_meti_ep002_results", url="https://www.enecho.meti.go.jp/statistics/electric_power/ep002/results.html", links=F, maxlinks=80, show=3000),
    dict(name="jp_meti_seidou_shigen", url="https://www.meti.go.jp/statistics/tyo/seidou/result/ichiran/07_shigen.html", links=F, maxlinks=60),
    dict(name="jp_meti_sekiyuka", url="https://www.meti.go.jp/statistics/tyo/sekiyuka/index.html", links=F + "|result", maxlinks=60),
    dict(name="jp_estat_trade_files", url="https://www.e-stat.go.jp/stat-search/files?page=1&toukei=00350300&tstat=000001013141", links=r"stat-search|file-download", maxlinks=80, show=1500),
    dict(name="jp_estat_trade_files_layout", url="https://www.e-stat.go.jp/stat-search/files?page=1&layout=datalist&toukei=00350300&tstat=000001013141&cycle=1&tclass1=000001013180&tclass2=000001013182", links=r"file-download|statInfId", maxlinks=80, show=1500),
    dict(name="jp_customs_download_page", url="https://www.customs.go.jp/toukei/info/tsdl.htm", links=r"e-stat|csv|zip|download", maxlinks=60, show=1500),
    dict(name="jp_customs_srch_lng", url="https://www.customs.go.jp/toukei/srch/index.htm?M=01&P=1,2,,,,,,,,4,1,2025,0,0,0,2,271111000,,,,,,,,,,1,,,,,,,,,,,,,,,,,,,,,20", show=1500),
    dict(name="jp_customs_srch_cgi", url="https://www.customs.go.jp/toukei/srch/indexe.htm?M=01&P=1,2,,,,,,,,4,1,2025,0,0,0,2,271111000,,,,,,,,,,1,,,,,,,,,,,,,,,,,,,,,20", show=1500),
    dict(name="jp_customs_suii", url="https://www.customs.go.jp/toukei/suii/html/time.htm", links=r"csv|data", maxlinks=80),
    dict(name="jp_mlit_dam", url="https://www.mlit.go.jp/river/toukei_chousa/index.html", links=r"dam|csv|xls", maxlinks=40),
    dict(name="jp_river_dam_summary", url="http://www1.river.go.jp/", links=r"cgi|dam", maxlinks=40),
    dict(name="jp_river_kawabou", url="https://www.river.go.jp/kawabou/pc/tm?zm=5&clat=36&clon=138&fld=0&mapType=0&viewGrpStg=0&viewRd=1&viewRW=1&viewRiver=1&viewPoint=1&ext=dam", show=500),
    dict(name="jp_occto", url="https://www.occto.or.jp/", show=300),
    dict(name="jp_jga_stats", url="https://www.gas.or.jp/tokei/", links=F + "|tokei", maxlinks=40),
    # ---- South Korea: data.go.kr KOGAS file datasets found earlier but never opened; KEEI / KESIS / KOSIS
    *[dict(name=f"kr_dgk_{i}", url=f"https://www.data.go.kr/data/{i}/fileData.do", links=r"atchFileId", show=1200)
      for i in (15049904, 15049932, 15040819, 3074325, 15066085, 15088371, 15065928, 15102989, 3053100, 15049906, 15157111)],
    *[dict(name=f"kr_dgk_search_{n}", url="https://www.data.go.kr/tcs/dss/selectDataSetList.do?dType=FILE&keyword=" + quote(kw),
           links=r"/data/\d+/fileData", maxlinks=40, show=200)
      for n, kw in (("kogas", "한국가스공사 천연가스"), ("sales", "천연가스 판매"), ("stock", "천연가스 재고"), ("power_gas", "발전용 천연가스"),
                    ("keei", "에너지경제연구원"), ("hydro", "수력 발전량 일별"), ("gen_hourly", "시간별 발전량"))],
    dict(name="kr_keei_home", url="https://www.keei.re.kr/", links=r"board|stat|pdf|xls", maxlinks=50, show=300),
    dict(name="kr_keei_monthly", url="https://www.keei.re.kr/board.es?mid=a10103020000&bid=0015", links=r"board|file|pdf|xls", maxlinks=50, show=800),
    dict(name="kr_kesis_monthly_board", url="https://www.kesis.net/board.es?mid=a10503000000&bid=0037", links=r"board|file|pdf|xls", maxlinks=50, show=800),
    dict(name="kr_kosis_gas_sales", url="https://kosis.kr/statHtml/statHtml.do?orgId=388&tblId=TX_38803_A019A", show=500),
    dict(name="kr_kogas_ir", url="https://www.kogas.or.kr/site/eng/1040403000000", links=F + "|board", maxlinks=40, show=1200),
    dict(name="kr_kogas_ir_ko", url="https://www.kogas.or.kr/site/koGas/1040403000000", links=F + "|board|down", maxlinks=40, show=1200),
    dict(name="kr_citygas", url="http://www.citygas.or.kr/info/stats.jsp", links=F + "|stat", maxlinks=40, show=800),
    # ---- China: Three Gorges water regime, MWR reservoirs, PipeChina, SHPGX, CEC, coal
    dict(name="cn_ctg_page", url="https://www.ctg.com.cn/sxjt/sqqk/index.html", links=r"\.js|eportal|action", maxlinks=40, show=600),
    dict(name="cn_ctg_data", method="POST", url="https://www.ctg.com.cn/eportal/ui?moduleId=50c13b5c83554779aad47d71c1d1d8d8&&struts.portlet.mode=view&struts.portlet.action=/portlet/waterFront!getDatas.action",
         data={"time": "2026-12-10"}, show=1500),
    dict(name="cn_ctg_data_old", method="POST", url="https://www.ctg.com.cn/eportal/ui?moduleId=50c13b5c83554779aad47d71c1d1d8d8&&struts.portlet.mode=view&struts.portlet.action=/portlet/waterFront!getDatas.action",
         data={"time": "2021-07-20"}, show=1500),
    dict(name="cn_ctg_http", method="POST", url="http://www.ctg.com.cn/eportal/ui?moduleId=50c13b5c83554779aad47d71c1d1d8d8&&struts.portlet.mode=view&struts.portlet.action=/portlet/waterFront!getDatas.action",
         data={"time": "2026-12-10"}, show=800),
    dict(name="cn_mwr_reservoir", url="http://xxfb.mwr.cn/hydroSearch/greatRsvr", show=1500),
    dict(name="cn_mwr_page", url="http://xxfb.mwr.cn/sq_dxsk.html", links=r"\.js|hydro", show=400),
    dict(name="cn_cjh", url="http://www.cjh.com.cn/sqindex.html", links=r"\.js|sq", show=600),
    dict(name="cn_cjw", url="http://www.cjw.gov.cn/zwzc/sssq/", links=r"sq|html", maxlinks=30, show=600),
    dict(name="cn_pipechina", url="https://www.pipechina.com.cn/", links=r"gpkf|kfxx|html", maxlinks=40, show=400),
    dict(name="cn_pipechina_open", url="https://gpkf.pipechina.com.cn/", links=r"\.js|api|html", maxlinks=40, show=400),
    dict(name="cn_shpgx", url="https://www.shpgx.com/html/xxzx.html", links=r"html|api", maxlinks=40, show=600),
    dict(name="cn_shpgx_lng", url="https://www.shpgx.com/html/yhtrq.html", links=r"html|api|\.js", maxlinks=40, show=600),
    dict(name="cn_cec_https", url="https://www.cec.org.cn/", show=300, timeout=25),
    dict(name="cn_cec_http", url="http://www.cec.org.cn/", show=300, timeout=25),
    dict(name="cn_cec_bare", url="https://cec.org.cn/", show=300, timeout=25),
    dict(name="cn_cec_ceci", url="https://www.cec.org.cn/menu/index.html?542", show=300, timeout=25),
    dict(name="cn_cec_english", url="https://english.cec.org.cn/", links=r"html|menu|api|\.js", maxlinks=40, show=600, timeout=25),
    dict(name="cn_nea_coal", url="https://www.nea.gov.cn/sjzz/mts/index.htm", links=r"html|json", maxlinks=30, show=600),
    dict(name="cn_ndrc_yx", url="https://www.ndrc.gov.cn/fggz/jjyxtj/mdyqy/", links=r"t20\d+", maxlinks=40, show=600),
    dict(name="cn_cctd", url="https://www.cctd.com.cn/", links=r"list|stock|kc", maxlinks=30, show=300),
    # ---- Taiwan: CPC open data on data.gov.tw
    dict(name="tw_datagov_cpc", url="https://data.gov.tw/api/front/dataset/list", method="POST",
         json={"bool": [{"fulltext": {"value": "天然氣"}}], "filter": [], "page_num": 1, "page_limit": 50, "tids": [], "sort": "_score_desc"},
         headers={"Content-Type": "application/json"}, show=3000),
    dict(name="tw_cpc_open", url="https://www.cpc.com.tw/opendata.aspx", links=r"csv|json|xml|open", maxlinks=60, show=600),
]
if __name__ == "__main__":
    run("p1", T)
