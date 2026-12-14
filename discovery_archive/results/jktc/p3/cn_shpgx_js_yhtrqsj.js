search();
function search(){
	var param = decodeURI($("#myform").serialize());
		gridpage({url:""+"/marketstock/dataList",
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
			        	var basename = ds.root[j]["basename"];
			        	var contprice = ds.root[j]["contprice"];
			        	var basenum = ds.root[j]["basenum"];
			        	var dealnum = ds.root[j]["dealnum"];
			        	var enddate = ds.root[j]["enddate"];
			        	var jsd = ds.root[j]["jsd"];
			        	var orderdate = ds.root[j]["orderdate"];
			        	var priceunit = ds.root[j]["priceunit"];
			        	var countunit = ds.root[j]["countunit"];
			        	content += "<tr role=\"row\" class=\"odd\">";
                                        content += "<td>"+orderdate+"</td>";
			        	content += "<td>"+basename+priceunit+"</td>";
			        	content += "<td>"+contprice+priceunit+"</td>";
			        	content += "<td>"+basenum+countunit+"</td>";
			        	content += "<td>"+dealnum+countunit+"</td>";
			        	content += "<td>"+enddate+"</td>";
			        	content += "<td>"+jsd+"</td>";
			        	content += "</tr>";
			        }
					return content;
			}
	});
}