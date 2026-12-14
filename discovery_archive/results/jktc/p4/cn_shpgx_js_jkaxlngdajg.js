search();
function search(){
	var param = decodeURI($("#myform1").serialize());
		gridpage({url:""+"/marketzhishu/dataList2",
                        param:param,
			bodyid : "tbody_content1",
			pagenavid : "pageNav",
			single : true,
			length : 25,
			async: true, 
			showType : 6,
			store:function(ds){
			        var content="";
			        for (var j = 0; j < ds.root.length; j++) {
			        	var strdate = ds.root[j]["strdate"];
			        	var tradeprice= ds.root[j]["tradeprice"];
			        	var timek=new Array();
			        	timek= ds.root[j]["tradeprice"].split(",");
			        	content += "<tr role=\"row\" class=\"odd\">";
			        	content += "<td>"+strdate+"</td>";
			        	content += "<td>"+timek[0]+"</td>";
content += "<td>"+timek[1]+"</td>";
content += "<td>"+timek[2]+"</td>";
			        	content += "</tr>";
			        }
                                         console.log(content);
					return content;
			}
	});
}