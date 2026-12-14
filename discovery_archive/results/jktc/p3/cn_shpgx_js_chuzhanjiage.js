search();
function search(){
	var param = decodeURI($("#myform").serialize());
		gridpage({url:""+"/marketzhishu/zhishuList",
			param : param,
			bodyid : "tbody_content",
			pagenavid : "pageNav",
			single : true,
			length : 25,
			async: true, 
			showType : 6,
			store:function(ds){
			        var content="";
			        for (var j = 0; j < ds.root.length; j++) {
			        	var strdate = ds.root[j]["strdate"];
			        	var retailprice = ds.root[j]["retailprice"];
			        	var area = ds.root[j]["area"];
                                        var areaname;
			        	if(area=='22')areaname="全国";
			        	if(area=='86')areaname="辽宁";
			        	if(area=='43')areaname="河北";
			        	if(area=='44')areaname="天津";
                                        if(area=='14')areaname="山东";
                                        if(area=='16')areaname="江苏";
                                        if(area=='19')areaname="浙江";
                                        if(area=='12')areaname="福建";
                                        if(area=='10')areaname="广东";
                                        if(area=='38')areaname="广西";
                                        if(area=='27')areaname="海南";
			        	content += "<tr role=\"row\" class=\"odd\">";
			        	content += "<td>"+strdate+"</td>";
			        	content += "<td>"+areaname+"</td>";
			        	content += "<td>"+retailprice+"</td>";
			        	content += "</tr>";
			        }

					return content;
			}
	});
}