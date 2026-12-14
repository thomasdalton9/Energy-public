lngsearch();
	function lngsearch(){
		var param = decodeURI($("#myform").serialize());
			gridpage({url:""+"/eplatform/lngdata/report/listHis",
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
							var startDate = ds.root[j]["startDate"];
							var companyName = ds.root[j]["companyName"];
							var factoryName = ds.root[j]["factoryName"];
			        	                var saleTo = (ds.root[j]["saleTo"]==null)?'-':ds.root[j]["saleTo"];
			        	                var price = (ds.root[j]["price"]==null)?'-':(ds.root[j]["price"]+'元/吨');
			        	                var sellbuy = (ds.root[j]["sellbuy"]==null)?'-':ds.root[j]["sellbuy"];			        	
						//	var saleTo = ds.root[j]["saleTo"];
						//	var price = ds.root[j]["price"];
						//	var sellbuy = ds.root[j]["sellbuy"];			        	
							content += "<tr role=\"row\" class=\"odd\">";
							content += "<td>"+startDate+"</td>";
							content += "<td>"+companyName+"</td>";
							content += "<td>"+factoryName+"</td>";
							content += "<td>"+saleTo+"</td>";
							content += "<td>"+price+"</td>";
							content += "</tr>";
						}
						return content;
				}
		});
	}	