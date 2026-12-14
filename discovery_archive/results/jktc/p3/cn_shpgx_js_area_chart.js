var popupChart = echarts.init(document.getElementById('popupChart'));
function popupChartShow(cd, areaname){
   var url="/marketzhishu/list/3/"+cd;
   var params={
   }
   jQuery.ajax({url:url,
	type:'post',
	async: false,      //ajax同步
	dataType:"json",
	data:params,//URL参数
	success:function(data){
		   //var data=eval("("+responseText+")");//转化为json串
		   var newpricek=new Array();
		   var timek=new Array();
		   var nowdate=data.nowdate;
		   newpricek=data.BASEPRICE.split(",");
		   timek=data.DATA.split(",");
		   /*确定Y轴的最大值和最小值*/
		   var max="";
		   var min="";
		   if(newpricek.length>0){
		       max=newpricek[newpricek.length-1];
		       min=newpricek[0];
		    for(var i=0;i<newpricek.length;i++){
		        if(newpricek[i]*1>max){
		          max=newpricek[i]*1;
		        }
		        if(newpricek[i]*1<min){
		          min=newpricek[i];
		        }
		     }
		   }
		  var max_y=Math.round(max*1.01);
		  var min_y=Math.round(min*0.99);
		  /*确定Y轴的最大值和最小值*/
		   if(areaname=="大连市(中石油)"){
		   popupChartline("国网大连接收站中石油LNG出厂价格指数",timek,newpricek,max_y,min_y,nowdate);
		   }
		   else{
		   popupChartline(areaname+"LNG出厂价格指数",timek,newpricek,max_y,min_y,nowdate);
		   }
	   },
	   error:function(){
         alert("错误");
       }
	
   });
}

"中LNG出厂价格指数"
				//var timek=['2017/12/07','2017/12/08','2017/12/11','2017/12/12','2017/12/13','2017/12/14','2017/12/15','2017/12/18','2017/12/19','2017/12/20','2017/12/21','2017/12/22','2017/12/25','2017/12/26','2017/12/27'];
				//var		  max_y=5200;
				//var		  min_y=3300;
			//	var		  newpricek = [4158, 4190, 4209,4253,4223,4205, 4219, 4234,4247,4249,4251,4255,4256,4253,4281];
				//var nowdate="";
				/*确定Y轴的最大值和最小值*/
				//hqline(timek,newpricek,max_y,min_y,nowdate);
function popupChartline(title,timek,newpricek,max_y,min_y,nowdate){
var option = {
        title : {
            text: title,
            textStyle:{
               fontSize:14,
            },
            subtext:nowdate,
            subtextStyle:{
               fontSize:12,
               align:'right'
            },
            itemGap:5
        },
	    dataZoom: {
	        show: true,
	        start : 0
	    },
        legend: {
            data:['价格']
        },
        toolbox: {
	        show : true,
	        feature : {
	            mark : {show: true}
	        }
        },
        xAxis: {
            type : 'category',
            boundaryGap : false,
            axisTick: {onGap:false},
            splitLine: {show:false},
            data : timek
        },
        yAxis: {
	          name:"价格（元/吨）",
	          max:max_y,
	          min:min_y,
	          type : 'value',
              scale:true,
              boundaryGap: [0.01, 0.01]
        },
        grid: {
	       left: '12%',
	       top:'17%',
	       right:'5%'
        },
        tooltip : {
	        trigger: 'axis',
	        formatter: function (params) {
	            var res = "<br/><span style='color:#fff;'>  时间： " + params[0].name+"</span> ";
	            //res += "<br/>  最新价: " + params[0].value + "  元 " ;
	            res += "<br/>  最新价: " + params[0].value;
	            return res;
	        }
       },
       series: [
                {
		            name: '现货价格',
		            type: 'line',
		            smooth:true,
		            data: newpricek
                }
       ]
};
// 使用刚指定的配置项和数据显示图表。
 popupChart.setOption(option,true);
}