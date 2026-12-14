lngsearch();
function lngsearch(){
	var param = decodeURI($("#myform").serialize());
		gridpage({url:""+"/eplatform/lngdata/report/listAll",
			param : param,
			bodyid : "tbody_content",
			pagenavid : "pageNav",
			single : true,
			length : 25,
			async: true, 
			showType : 6,
			store:function(ds){
			        var content="";
			        for (var j = 0; j < ds.data.length; j++) {
			        	var startDate = ds.data[j]["startDate"];
			        	var companyName = ds.data[j]["companyName"];
			        	var factoryName = ds.data[j]["factoryName"];
			        	var saleTo = (ds.data[j]["saleTo"]==null)?'-':ds.data[j]["saleTo"];
			        	var price = (ds.data[j]["price"]==null)?'-':(ds.data[j]["price"]+'元/吨');
			        	var sellbuy = (ds.data[j]["sellbuy"]==null)?'-': ds.data[j]["sellbuy"];			        	
			        	content += "<tr role=\"row\" style=\"text-align:center;height: 30px;\">";
			        	content += "<td style=\"text-overflow: ellipsis;overflow:hidden;white-space: nowrap;\">"+startDate+"</td>";
			        	content += "<td style=\"text-overflow: ellipsis;overflow:hidden;white-space: nowrap;\">"+companyName+"</td>";
			        	content += "<td style=\"text-overflow: ellipsis;overflow:hidden;white-space: nowrap;\">"+factoryName+"</td>";
			        	content += "<td style=\"text-overflow: ellipsis;overflow:hidden;white-space: nowrap;\">"+saleTo+"</td>";
			        	content += "<td style=\"text-overflow: ellipsis;overflow:hidden;white-space: nowrap;\">"+price+"</td>";
			        	content += "<td style=\"text-overflow: ellipsis;overflow:hidden;white-space: nowrap;\">"+sellbuy+"</td>";
			        	content += "</tr>";
			        }
					return content;
			}
	});
}