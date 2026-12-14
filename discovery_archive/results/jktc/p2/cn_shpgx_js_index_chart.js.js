
var myChart7 = echarts.init(document.getElementById('chart7'));
var rootPath="";
hqShow7();
function hqShow7(){
   var url="/marketzhishu/list9";
   var params={
   }
   jQuery.ajax({url:url,
	type:'post',
	async: false,      //ajax同步
	dataType:"html",
	data:params,//URL参数
	success:function(responseText){
		try{
		   var data=eval("("+responseText+")");//转化为json串
		   var newpricek=new Array();
		   var timek=new Array();
		   var nowdate=data.nowdate;
		   newpricek=data.BASEPRICE_petrol.split(",");
		   timek=data.DATA_petrol.split(",");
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
		  var max_y=Math.round(max*1.04);
		  var min_y=Math.round(min*0.96);
	}catch(e){}
		  /*确定Y轴的最大值和最小值*/
		   hqline7(timek,newpricek,max_y,min_y,nowdate);                     
	   },
	   error:function(){
         alert("错误");
       }
	
   });
}


function hqline7(timek,newpricek,max_y,min_y,nowdate){
var option = {
    tooltip : {
	        trigger: 'axis',
	        formatter: function (params) {
	            var res = "<br/><span style='color:#fff;'>  时间： " + params[0].name+"</span> ";
	            res += "<br/>  最新价: " + params[0].value  ;
	            return res;
	        }
       },
        title : {
             text: "中国进口现货LNG到岸价格（CLD）(近月)（不含关税、增值税、加工费）",
            textStyle:{
               fontSize:13,
            },
/*
            subtext:nowdate,
            subtextStyle:{
               fontSize:12,
               align:'right'
            },
*/
            subtext:"m月为当月，m月15日（含）之前为（m+1）月，15日之后为（m+2）月",
            subtextStyle:{
               fontSize:12,
               fontWeight: "bolder",
               color:'rgba(100, 100, 100, 1)'              
            },
            itemGap:3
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
	     name:"单位:美元/百万英热单位",
             nameGap: 4,
	     max:max_y,
	     min:min_y,
	     type : 'value',
             scale:true,
             boundaryGap: [0.01, 0.01]
        },
        grid: {
	       left: '11%',
	       top:'19%',
	       right:'5%'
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
 myChart7.setOption(option,true);
}


// var myChart6 = echarts.init(document.getElementById('chart6'));
// var rootPath="";
// var strdate = "";
// hqShow6(strdate);
// function hqShow6(strdate){
// 	var url="/marketzhishu/list5";
// 	var params={
// 		type:'zs'	
// 	}
//   jQuery.ajax({url:url,
// 	type:'post',
// 	async: false,      //ajax同步
// 	data:params,
// 	success:function(responseText){
// 		try{
// 		   var timek1=new Array();
// 		   var timek2=new Array();
// 		   var prive1 = new Array();
		
// 		   timek1=responseText.DATA_petrol.split(",");
// 		   timek2=responseText.DATA_petrol.split(",");
// 		   prive1 = responseText.BASEPRICE_petrol.split("|");
// 		   var finalprive1 = new Array();
// 		   var finalprive2 = new Array();
// 		   var num1 = timek1.length;
// 		   var num2 = timek2.length;
// 		   for(var k = 0;k<prive1.length;k++){
// 			   var p = eval("("+prive1[k]+")");
// 			   if(p.value==null || p.value=="" || p.value=="null"){
// 				   timek1.splice(k-(num1-timek1.length), 1);
// 			   }else{
// 				   finalprive1.push(p.value);
// 			   }
// 			   if(p.value2==null || p.value2=="" || p.value2=="null"){
// 				   timek2.splice(k-(num2-timek2.length), 1);
// 			   }else{
// 				   finalprive2.push(p.value2);
// 			   }
// 		   }
// 		}catch(e){}
// hqline6(timek1,timek2,finalprive1,finalprive2);

// 	   },
// 	   error:function(){
//          alert("错误");
//        }
//   });
// }


// function hqline6(timek1,timek2,finalprive1,finalprive2){
// option = {
//        tooltip : {
//             trigger: 'axis',
//             formatter: function (params) {
//                 var res = "<span style='color:#fff;'>  时间： " + params[0].name+"</span> ";
//                 res += "<br/>  当前指数: " + params[0].value;
//                 return res;
//             }
//        },
//     title: {
//         text: '中国液化丙烷进口到岸价格指数 （不含关税 增值税 加工费）',
//         textStyle:{
//                fontSize:14,               
//             },
//         subtext:"该指数由海关总署全球贸易监测分析中心和上海石油天然气交易中心联合发布",
//             subtextStyle:{
//                fontSize:13,
//                color:'rgba(0, 0, 0, 1)',
//                fontFamily:'serif',
//                //fontWeight:'bold',
//                align:'right'
//             },
//             itemGap:3
//     },
    
//     legend: {
//         data:['液化丙烷','液化丁烷'],
//         selectedMode:'single',
//         right:0,
//         top: 22
        
//     },
//     grid: {
//         left: '5%',
//         right: '5%',
//         top: '25%',
//         bottom: '14%',
//         containLabel: true
//     },
 
//     xAxis: {
//         type: 'category',
//         boundaryGap: false,
//         data: timek1
//     },
//     yAxis: {
//         type: 'value',
//         name:"基期:2019年第一周,价格:3541元/吨,指数:100点",
//         nameTextStyle:{
// 			padding:[0,0,0,180]
// 		}
//     },
//     dataZoom: [
//         {
//             type: 'slider',
//             xAxisIndex: 0,
//             filterMode: 'empty'
//         },

//         {
//             type: 'inside',
//             xAxisIndex: 0,
//             filterMode: 'empty'
//         }

//     ],
//     series: [
        
      
//     {
//          name: '液化丙烷',
// 		smooth:true,
//         data:finalprive1,
//         datax:timek1,
//         type: 'line'
//     },
//     {
//          name: '液化丁烷',
// 		smooth:true,
//         data:  finalprive2,
//         datax:timek2,
//         type: 'line'
//     }
//     ]
// };

// // 使用刚指定的配置项和数据显示图表。
//  myChart6.setOption(option,true);
// };

// myChart6.on('legendselectchanged', function(params) {

// var option = this.getOption(); 
// if(params.name=='液化丙烷'){
// 	option.title[0].text='中国液化丙烷进口到岸价格指数 （不含关税 增值税 加工费）';
// 	option.yAxis[0].name='基期:2019年第一周,价格:3541元/吨,指数:100点';
// 	option.xAxis[0].data=option.series[0].datax;
// 	this.setOption(option);
// }
// else{
// 	option.title[0].text='中国液化丁烷进口到岸价格指数 （不含关税 增值税 加工费）';
// 	option.yAxis[0].name='基期:2019年第一周,价格:3535元/吨,指数:100点';
// 	option.xAxis[0].data=option.series[1].datax;
// 	this.setOption(option);
// }
// });

// var myChart1 = echarts.init(document.getElementById('chart1'));
// var rootPath="";
// hqShow();
// function hqShow(){
//    var url="/marketzhishu/list/3/22";
//    var params={
//    }
//    jQuery.ajax({url:url,
// 	type:'post',
// 	async: false,      //ajax同步
// 	dataType:"html",
// 	data:params,//URL参数
// 	success:function(responseText){
// 		try{
// 		   var data=eval("("+responseText+")");//转化为json串
// 		   var newpricek=new Array();
// 		   var timek=new Array();
// 		   var nowdate=data.nowdate;
// 		   newpricek=data.BASEPRICE.split(",");
// 		   timek=data.DATA.split(",");
		   
// 		   /*确定Y轴的最大值和最小值*/
// 		   var max="";
// 		   var min="";
// 		   if(newpricek.length>0){
// 		       max=newpricek[newpricek.length-1];
// 		       min=newpricek[0];
// 		    for(var i=0;i<newpricek.length;i++){
// 		        if(newpricek[i]*1>max){
// 		          max=newpricek[i]*1;
// 		        }
// 		        if(newpricek[i]*1<min){
// 		          min=newpricek[i];
// 		        }
// 		     }
// 		   }
// 		  var max_y=Math.round(max*1.01);
// 		  var min_y=Math.round(min*0.99);
// 	}catch(e){}
// 		  /*确定Y轴的最大值和最小值*/
// 		   hqline(timek,newpricek,max_y,min_y,nowdate);
// 	   },
// 	   error:function(){
//          alert("错误");
//        }
	
//    });
// }
// 				//var timek=['2017/12/07','2017/12/08','2017/12/11','2017/12/12','2017/12/13','2017/12/14','2017/12/15','2017/12/18','2017/12/19','2017/12/20','2017/12/21','2017/12/22','2017/12/25','2017/12/26','2017/12/27'];
// 				//var		  max_y=5200;
// 				//var		  min_y=3300;
// 			//	var		  newpricek = [4158, 4190, 4209,4253,4223,4205, 4219, 4234,4247,4249,4251,4255,4256,4253,4281];
// 				//var nowdate="";
// 				/*确定Y轴的最大值和最小值*/
// 				//hqline(timek,newpricek,max_y,min_y,nowdate);
// function hqline(timek,newpricek,max_y,min_y,nowdate){
// var option = {
//         title : {
//             text: "中国LNG出厂价格指数",
//             textStyle:{
//                fontSize:14,
//             },
//             subtext:nowdate,
//             subtextStyle:{
//                fontSize:12,
//                align:'right'
//             },
//             itemGap:5
//         },
// 	    dataZoom: {
// 	        show: true,
// 	        start : 0
// 	    },
//         legend: {
//             data:['价格']
//         },
//         toolbox: {
// 	        show : true,
// 	        feature : {
// 	            mark : {show: true}
// 	        }
//         },
//         xAxis: {
//             type : 'category',
//             boundaryGap : false,
//             axisTick: {onGap:false},
//             splitLine: {show:false},
//             data : timek
//         },
//         yAxis: {
// 	          name:"价格（元/吨）",
// 	          max:max_y,
// 	          min:min_y,
// 	          type : 'value',
//               scale:true,
//               boundaryGap: [0.01, 0.01]
//         },
//         grid: {
// 	       left: '7%',
// 	       top:'17%',
// 	       right:'5%'
//         },
//         tooltip : {
// 	        trigger: 'axis',
// 	        formatter: function (params) {
// 	            var res = "<span style='color:#fff;'>  时间： " + params[0].name+"</span> ";
// 	            res += "<br/>  当前价格: " + params[0].value + "  元/吨 " ;
// 	            return res;
// 	        }
//        },
//        series: [
//                 {
// 		            name: '现货价格',
// 		            type: 'line',
// 		            smooth:true,
// 		            data: newpricek
//                 }
//        ]
// };
// // 使用刚指定的配置项和数据显示图表。
//  myChart1.setOption(option,true);
// }


// var myChart5 = echarts.init(document.getElementById('chart5'));
// var rootPath="";
// var strdate = "";
// hqShow5(strdate);
// function hqShow5(strdate){
// 	var url = "/dataprovide/zhishunew/list6";
// 	var params = {
// 		type:'zs'
// 	}
// 	jQuery.ajax({
// 		url : url,
// 		type : 'post',
// 		async : false, //ajax同步
// 		data:params,
// 		success : function(responseText) {
// 			try{
// 			var timek = new Array();
// 			var prive1 = new Array();

// 			timek = responseText.DATEDATA.split(",");
// 			prive1 = responseText.BASEPRICE.split("|");
// 			var finalprive = new Array();
// 			var num = timek.length;
// 		    for(var k = 0;k<prive1.length;k++){
// 			   var p = eval("("+prive1[k]+")");
// 			   if(p.value==null || p.value=="" || p.value=="null"){
//    				   timek.splice(k-(num-timek.length), 1);
//    			   }else{
//    				   finalprive.push(p.value);
//    			   }
// 		    }
// 			}catch(e){}
// 			hqline5(timek,finalprive);

// 		},
// 		error : function() {
// 			alert("错误");
// 		}
// 	});
// }
			
// function hqline5(timek,finalprive) {
// option = {
//        tooltip : {
//             trigger: 'axis',
//             formatter: function (params) {
//                 var res = "<span style='color:#fff;'>  时间： " + params[0].name+"</span> ";
//                 res += "<br/>  当前指数: " + params[0].value;
//                 return res;
//             }
//        },
//     title: {
//         text: '中国原油进口到岸价格指数  CIF（不含关税 增值税 加工费）',
//         textStyle:{
//                fontSize:14,               
//             },
//         subtext:"该指数由海关总署全球贸易监测分析中心和上海石油天然气交易中心联合发布",
//             subtextStyle:{
//                fontSize:13,
//                color:'rgba(0, 0, 0, 1)',
//                fontFamily:'serif',
//                //fontWeight:'bold',
//                align:'right'
//             },
//             itemGap:3
//     },
//     /*
//     legend: {
//         data:['综合','轻质','中质','重质'],
//         selectedMode:'single',
//         right:0,
//         top: 22
        
//     },*/
//     grid: {
//         left: '5%',
//         right: '5%',
//         top: '25%',
//         bottom: '14%',
//         containLabel: true
//     },
 
//     xAxis: {
//         type: 'category',
//         boundaryGap: false,
//         data: timek
//     },
//     yAxis: {
//         type: 'value',
//         name:"基期:2018年第一周,价格:3114元/吨,指数:100点",
//         nameTextStyle:{
// 			padding:[0,0,0,181]
// 		}
//     },
//     dataZoom: [
//         {
//             type: 'slider',
//             xAxisIndex: 0,
//             filterMode: 'empty'
//         },

//         {
//             type: 'inside',
//             xAxisIndex: 0,
//             filterMode: 'empty'
//         }

//     ],
//     series: [
//     	{
//             name: '价格指数',
// 			smooth:true,
//            data:finalprive,
//            type: 'line'
//        }
//        /*
//         {
//          name: '综合',
//       showAllSymbol:true,
//         tooltip:{
//              formatter(params) {
//         const item = params;
//          return ''+item.name+'<br/>'+item.data;
//              }
//              },
//         data:finalprive1,
//         type: 'line'
//     },
//         {
//          name: '轻质',
//       showAllSymbol:true,
//         tooltip:{
        
//              formatter(params) {
//         const item = params;
//          return ''+item.name+'<br/>'+item.data;
//              }
//              },
//         data:  finalprive2,
//         type: 'line'
//     },
//     {
//          name: '中质',
//       showAllSymbol:true,
//         tooltip:{
        
//              formatter(params) {
//         const item = params;
//          return ''+item.name+'<br/>'+item.data;
//              }
//              },
//         data: finalprive3,
//         type: 'line'
//     },
//     {
//          name: '重质',
//       showAllSymbol:true,
//         tooltip:{
        
//              formatter(params) {
//         const item = params;
//          return ''+item.name+'<br/>'+item.data;
//              }
//              },
//         data:  finalprive4,
//         type: 'line'
//     }*/
//     ]
// };

// // 使用刚指定的配置项和数据显示图表。
//  myChart5.setOption(option,true);
// }

/*
myChart5.on('legendselectchanged', function(params) {

var option = this.getOption(); 
if(params.name=='综合'){
	option.title[0].text='中国原油综合进口到岸价格指数  CIF（不含关税 增值税）';
	this.setOption(option);
}
if(params.name=='轻质'){
	option.title[0].text='中国轻质原油进口到岸价格指数  CIF（不含关税 增值税）';
	this.setOption(option);
}
if(params.name=='中质'){
	option.title[0].text='中国中质原油进口到岸价格指数  CIF（不含关税 增值税）';
	this.setOption(option);
}
if(params.name=='重质'){
	option.title[0].text='中国重质原油进口到岸价格指数  CIF（不含关税 增值税）';
	this.setOption(option);
}
});*/

// var myChart2 = echarts.init(document.getElementById('chart2'));
// var rootPath="";
// var strdate = "";
// hqShow2(strdate);
// function hqShow2(strdate){
//    var url="/marketzhishu/list4";
//   var params={
// 	  type:'zs'	
//    }
//   jQuery.ajax({url:url,
// 	type:'post',
// 	async: false,      //ajax同步
// 	data:params,
// 	success:function(responseText){
// 		try{
// 		   var timek=new Array();
// 		   var prive1 = new Array();
		
// 		   timek=responseText.DATA_petrol.split(",");
// 		   prive1 = responseText.BASEPRICE_petrol.split("|");
// 		   var finalprive = new Array();
// 		   var num = timek.length;
// 		   for(var k = 0;k<prive1.length;k++){
// 			   var p = eval("("+prive1[k]+")");
// 			   if(p.value==null || p.value=="" || p.value=="null"){
//    				   timek.splice(k-(num-timek.length), 1);
//    			   }else{
//    				   finalprive.push(p.value);
//    			   }
// 		   }
// 	}catch(e){}
// hqline2(timek,finalprive);	
// 	   },
// 	   error:function(){
//          alert("错误");
//        }
	
//   });



   
// //		   hqline2(timek);
	 
// }
			
// function hqline2(timek,finalprive){

// option = {
//     tooltip : {
//             trigger: 'axis',
//             formatter: function (params) {
//                 var res = "<span style='color:#fff;'>  时间： " + params[0].name+"</span> ";
//                 res += "<br/>  当前指数: " + params[0].value  ;
//                 return res;
//             }
//        },
//     title:{
      
//         text:'中国LNG综合进口到岸价格指数  CIF（不含关税 增值税 加工费）',
//           textStyle:{
//                fontSize:14,               
//             },
//         subtext:"该指数由海关总署全球贸易监测分析中心和上海石油天然气交易中心联合发布",
//             subtextStyle:{
//                fontSize:13,
//                color:'rgba(0, 0, 0, 1)',
//                fontFamily:'serif',
//                align:'right'
//             },
//             itemGap:3
//     },

// grid: {
// 	       left: '7%',
// 	       top:'25%',
// 	       right:'5%'
// },
   
//     xAxis: {
//         type: 'category',
//         axisTick: {
// alignWithLabel: true,
// interval: 0,
// rotate: -30,
// margin: -15
// },
// axisLabel: {
// interval: 0,
// rotate: 40
// },
//         boundaryGap : false,
//         name:'日期',
//           axisLabel: {
//             formatter: '{value}'
//         },
//         data:timek
//     },
//     yAxis: {
//     	      type: 'value',
// //         name:"价格(人民币/吨)",
//          name:"基期:2018年第一周,价格:2853元/吨,指数:100点",
//          nameTextStyle:{
//  			padding:[0,0,0,177]
//  		},
// 	     scale:true,
//          boundaryGap: [0.01, 0.01]
       
//     },dataZoom: [{
//         type: 'inside',
//         start: 0,
//         end: 10000000
//     }, {
//         start: 0,
//         end: 10,
//         handleIcon: 'M10.7,11.9v-1.3H9.3v1.3c-4.9,0.3-8.8,4.4-8.8,9.4c0,5,3.9,9.1,8.8,9.4v1.3h1.3v-1.3c4.9-0.3,8.8-4.4,8.8-9.4C19.5,16.3,15.6,12.2,10.7,11.9z M13.3,24.4H6.7V23h6.6V24.4z M13.3,19.6H6.7v-1.4h6.6V19.6z',
//         handleSize: '80%',
//         handleStyle: {
//             color: '#fff',
//             shadowBlur: 3,
//             shadowColor: 'rgba(0, 0, 0, 0.6)',
//             shadowOffsetX: 2,
//             shadowOffsetY: 2
//         }
//     }],
//     series: [{
//          name: '综合价格',
// 		smooth:true,
//         data: finalprive,
//         type: 'line'
//     }]
// };
// // 使用刚指定的配置项和数据显示图表。
//  myChart2.setOption(option,true);
// }


// var myChart3 = echarts.init(document.getElementById('chart3'));
// var rootPath="";
// hqShow3();
// function hqShow3(){
//    var url="/marketzhishu/list2";
//    var params={
//    }
//    jQuery.ajax({url:url,
// 	type:'post',
// 	async: false,      //ajax同步
// 	dataType:"html",
// 	data:params,//URL参数
// 	success:function(responseText){
// 		try{
// 		   var data=eval("("+responseText+")");//转化为json串
// 		   var newpricek=new Array();
// 		   var timek=new Array();
// 		   var nowdate=data.nowdate;
// 		   newpricek=(data.BASEPRICE_petrol+","+data.BASEPRICE_diesel).split(",");
// 		   newpricek_petrol=data.BASEPRICE_petrol.split(",");
// 		   newpricek_diesel=data.BASEPRICE_diesel.split(",");
// 		   //timek=data.DATA_petrol.split(",");
// 		   timek=data.DATA_diesel.split(",");
// 		   /*确定Y轴的最大值和最小值*/
// 		   var max="";
// 		   var min="";
// 		   if(newpricek.length>0){
// 		       max=newpricek[newpricek.length-1];
// 		       min=newpricek[0];
// 		    for(var i=0;i<newpricek.length;i++){
// 		        if(newpricek[i]*1>max){
// 		          max=newpricek[i]*1;
// 		        }
// 		        if(newpricek[i]*1<min){
// 		          min=newpricek[i];
// 		        }
// 		     }
// 		   }
// 		  var max_y=Math.round(max*1.01);
// 		  var min_y=Math.round(min*0.99);
// 		}catch(e){}
// 		  /*确定Y轴的最大值和最小值*/
// 		   hqline3(timek,newpricek_petrol,newpricek_diesel,max_y,min_y,nowdate);
		   
// 	   },
// 	   error:function(){
//          alert("错误");
//        }
	
//    });
// }
// 			//	var myChart3 = echarts.init(document.getElementById('chart3'));
// 			//	var timek=['2017/12/07','2017/12/08','2017/12/11','2017/12/12','2017/12/13','2017/12/14','2017/12/15','2017/12/18','2017/12/19','2017/12/20','2017/12/21','2017/12/22','2017/12/25','2017/12/26','2017/12/27'];
// 			//	var		  max_y=5200;
// 			//	var		  min_y=2300;
// 			//	var		  newpricek = [4158, 4190, 4209,4253,4223,4205, 4219, 4234,4247,4249,4251,4255,4256,4253,4281];
// 			//	var		  newpricek2 = [3158, 3190, 3209,3253,3223,3205, 3219, 3234,3247,3249,3251,3255,3256,3253,3281];
// 			//	var nowdate="";
// 				/*确定Y轴的最大值和最小值*/
// 			//	hqline(timek,newpricek,newpricek2,max_y,min_y,nowdate);
// function hqline3(timek,newpricek,newpricek2,max_y,min_y,nowdate){
// var option = {
//         title : {
//             text: "中国汽柴油批发价格",
//             textStyle:{
//                fontSize:14,
//             },
//             subtext:nowdate,
//             subtextStyle:{
//                fontSize:12,
//                align:'right'
//             },
//             itemGap:5
//         },
// 	    dataZoom: {
// 	        show: true,
// 	        start : 0
// 	    },
//         legend: {
//             data:['92号汽油','0号柴油']
//         },
//         toolbox: {
// 	        show : true,
// 	        feature : {
// 	            mark : {show: true}
// 	        }
//         },
//         xAxis: {
//             type : 'category',
//             boundaryGap : false,
//             showMaxLabel:true,
//             axisTick: {onGap:false},
//             splitLine: {show:false},
//             data : timek
//         },
//         yAxis: {
// 	          name:"价格（元/吨）",
// 	          max:max_y,
// 	          min:min_y,
// 	          type : 'value',
//               scale:true,
//               boundaryGap: [0.01, 0.01]
//         },
//         grid: {
// 	       left: '7%',
// 	       top:'17%',
// 	       right:'5%'
//         },
//         tooltip : {
// 	        trigger: 'axis',
// 	        formatter: function (params) {
// 	            var res = "<br/><span style='color:#fff;'>  " + params[0].name+"</span> ";
// 	            res += "<br/>  92号汽油: " + params[0].value + "  元 " ;
// 	            res += "<br/>  0号柴油: " + params[1].value + "  元 " ;
// 	            return res;
// 	        }
//        },
//        series: [
//                 {
// 		            name: '92号汽油',
// 		            type: 'line',
// 		            smooth:true,
// 		            data: newpricek
//                 },
//                  {
// 		            name: '0号柴油',
// 		            type: 'line',
// 		            smooth:true,
// 		            data: newpricek2
//                 }
//        ]
// };
// // 使用刚指定的配置项和数据显示图表。
//  myChart3.setOption(option,true);
// }

// var myChart4 = echarts.init(document.getElementById('chart4'));
// var rootPath="";
// hqShow4();
// function hqShow4(){
//    var url="/dataprovide/zhishu/list3";
//    var params={
//    }
//    jQuery.ajax({url:url,
// 	type:'post',
// 	async: false,      //ajax同步
// 	dataType:"html",
// 	data:params,//URL参数
// 	success:function(responseText){
// 		try{
// 		   var data = eval("("+responseText+")");//转化为json串
// 		   var newpricek=new Array();
// 		   var timek=new Array();
// 		   var nowdate=data.nowdate;
		   
// 		   var mballoon_23 = [];
// 		   var mballoon_24 = [];
// 		   var mballoon_25 = [];
// 		   var mballoon_26 = [];
//                    var mballoon_38 = [];
// 		   var mballoon_39 = [];
// 		   var mballoon_40 = [];
// 		   var mballoon_41 = [];
		   
		   
// 		   newpricek=(data.BASEPRICE_16+","+data.BASEPRICE_18+","+data.BASEPRICE_15+","+data.BASEPRICE_17+","+data.BASEPRICE_38+","+data.BASEPRICE_39+","+data.BASEPRICE_40+","+data.BASEPRICE_41).split(",");
// 		   newpricek_23=data.BASEPRICE_16.split(",");
// 		   newpricek_24=data.BASEPRICE_18.split(",");
// 		   newpricek_25=data.BASEPRICE_15.split(",");
// 		   newpricek_26=data.BASEPRICE_17.split(",");
// 		   newpricek_38=data.BASEPRICE_38.split(",");
// 		   newpricek_39=data.BASEPRICE_39.split(",");
// 		   newpricek_40=data.BASEPRICE_40.split(",");
// 		   newpricek_41=data.BASEPRICE_41.split(",");
// 		   //timek=data.DATA_23.split(",");
// 		   timek=data.DATA_18.split(",");
// 		   /*确定Y轴的最大值和最小值*/
// 		   var max="";
// 		   var min="";
// 		   if(newpricek.length>0){
// 		       max=newpricek[newpricek.length-1];
// 		       min=newpricek[0];
// 		    for(var i=0;i<newpricek.length;i++){
// 		        if(newpricek[i]*1>max){
// 		          max=newpricek[i]*1;
// 		        }
// 		        if(newpricek[i]*1<min){
// 		          min=newpricek[i];
// 		        }
// 		     }
// 		   }
// 		  var max_y=Math.round(max*1.01);
// 		  //var min_y=Math.round(min*0.99);
// 		  //var max_y=4850
// 		  var min_y=2500;
// 		  /*确定Y轴的最大值和最小值*/
// 	}catch(e){}
// 		   hqline4(timek,newpricek_23,newpricek_24,newpricek_25,newpricek_26,newpricek_38,newpricek_39,newpricek_40,newpricek_41,max_y,min_y,nowdate,mballoon_23,mballoon_24,mballoon_25,mballoon_26,mballoon_38,mballoon_39,mballoon_40,mballoon_41);
		   
// 	   },
// 	   error:function(){
//          alert("错误");
//        }
	
//    });
// }
// 			//	var myChart3 = echarts.init(document.getElementById('chart3'));
// 			//	var timek=['2017/12/07','2017/12/08','2017/12/11','2017/12/12','2017/12/13','2017/12/14','2017/12/15','2017/12/18','2017/12/19','2017/12/20','2017/12/21','2017/12/22','2017/12/25','2017/12/26','2017/12/27'];
// 			//	var		  max_y=5200;
// 			//	var		  min_y=2300;
// 			//	var		  newpricek = [4158, 4190, 4209,4253,4223,4205, 4219, 4234,4247,4249,4251,4255,4256,4253,4281];
// 			//	var		  newpricek2 = [3158, 3190, 3209,3253,3223,3205, 3219, 3234,3247,3249,3251,3255,3256,3253,3281];
// 			//	var nowdate="";
// 				/*确定Y轴的最大值和最小值*/
// 			//	hqline(timek,newpricek,newpricek2,max_y,min_y,nowdate);
// function hqline4(timek,newpricek,newpricek2,newpricek3,newpricek4,newpricek5,newpricek6,newpricek7,newpricek8,max_y,min_y,nowdate,mballoon_23,mballoon_24,mballoon_25,mballoon_26,mballoon_38,mballoon_39,mballoon_40,mballoon_41){
// var option = {
//         title : {
//             text: "海油华东市场基准价格",
//             textStyle:{
//                fontSize:14,
//             },
//             subtext:nowdate,
//             subtextStyle:{
//                fontSize:12,
//                align:'right'
//             },
//             itemGap:5
//         },
// 	    dataZoom: {
// 	        show: true,
// 	        start : 0
// 	    },
//         legend: {
// 			data:[{name:'宁波-上海',icon:"path://M10.041 17l-4.5-4.319 1.395-1.435 3.08 2.937 7.021-7.183 1.422 1.409-8.418 8.591zm-5.041-15c-1.654 0-3 1.346-3 3v14c0 1.654 1.346 3 3 3h14c1.654 0 3-1.346 3-3v-14c0-1.654-1.346-3-3-3h-14zm19 3v14c0 2.761-2.238 5-5 5h-14c-2.762 0-5-2.239-5-5v-14c0-2.761 2.238-5 5-5h14c2.762 0 5 2.239 5 5z"},
// 			{name:'宁波-安徽',icon:"path://M10.041 17l-4.5-4.319 1.395-1.435 3.08 2.937 7.021-7.183 1.422 1.409-8.418 8.591zm-5.041-15c-1.654 0-3 1.346-3 3v14c0 1.654 1.346 3 3 3h14c1.654 0 3-1.346 3-3v-14c0-1.654-1.346-3-3-3h-14zm19 3v14c0 2.761-2.238 5-5 5h-14c-2.762 0-5-2.239-5-5v-14c0-2.761 2.238-5 5-5h14c2.762 0 5 2.239 5 5z"},
// 			{name:'宁波-浙江',icon:"path://M10.041 17l-4.5-4.319 1.395-1.435 3.08 2.937 7.021-7.183 1.422 1.409-8.418 8.591zm-5.041-15c-1.654 0-3 1.346-3 3v14c0 1.654 1.346 3 3 3h14c1.654 0 3-1.346 3-3v-14c0-1.654-1.346-3-3-3h-14zm19 3v14c0 2.761-2.238 5-5 5h-14c-2.762 0-5-2.239-5-5v-14c0-2.761 2.238-5 5-5h14c2.762 0 5 2.239 5 5z"},
// 			{name:'宁波-江苏',icon:"path://M10.041 17l-4.5-4.319 1.395-1.435 3.08 2.937 7.021-7.183 1.422 1.409-8.418 8.591zm-5.041-15c-1.654 0-3 1.346-3 3v14c0 1.654 1.346 3 3 3h14c1.654 0 3-1.346 3-3v-14c0-1.654-1.346-3-3-3h-14zm19 3v14c0 2.761-2.238 5-5 5h-14c-2.762 0-5-2.239-5-5v-14c0-2.761 2.238-5 5-5h14c2.762 0 5 2.239 5 5z"},
// 			{name:'宁波-河南',icon:"path://M10.041 17l-4.5-4.319 1.395-1.435 3.08 2.937 7.021-7.183 1.422 1.409-8.418 8.591zm-5.041-15c-1.654 0-3 1.346-3 3v14c0 1.654 1.346 3 3 3h14c1.654 0 3-1.346 3-3v-14c0-1.654-1.346-3-3-3h-14zm19 3v14c0 2.761-2.238 5-5 5h-14c-2.762 0-5-2.239-5-5v-14c0-2.761 2.238-5 5-5h14c2.762 0 5 2.239 5 5z"},
//                         {name:'滨海-江苏',icon:"path://M10.041 17l-4.5-4.319 1.395-1.435 3.08 2.937 7.021-7.183 1.422 1.409-8.418 8.591zm-5.041-15c-1.654 0-3 1.346-3 3v14c0 1.654 1.346 3 3 3h14c1.654 0 3-1.346 3-3v-14c0-1.654-1.346-3-3-3h-14zm19 3v14c0 2.761-2.238 5-5 5h-14c-2.762 0-5-2.239-5-5v-14c0-2.761 2.238-5 5-5h14c2.762 0 5 2.239 5 5z"},
//                         {name:'滨海-安徽',icon:"path://M10.041 17l-4.5-4.319 1.395-1.435 3.08 2.937 7.021-7.183 1.422 1.409-8.418 8.591zm-5.041-15c-1.654 0-3 1.346-3 3v14c0 1.654 1.346 3 3 3h14c1.654 0 3-1.346 3-3v-14c0-1.654-1.346-3-3-3h-14zm19 3v14c0 2.761-2.238 5-5 5h-14c-2.762 0-5-2.239-5-5v-14c0-2.761 2.238-5 5-5h14c2.762 0 5 2.239 5 5z"},
//                         {name:'滨海-河南',icon:"path://M10.041 17l-4.5-4.319 1.395-1.435 3.08 2.937 7.021-7.183 1.422 1.409-8.418 8.591zm-5.041-15c-1.654 0-3 1.346-3 3v14c0 1.654 1.346 3 3 3h14c1.654 0 3-1.346 3-3v-14c0-1.654-1.346-3-3-3h-14zm19 3v14c0 2.761-2.238 5-5 5h-14c-2.762 0-5-2.239-5-5v-14c0-2.761 2.238-5 5-5h14c2.762 0 5 2.239 5 5z"}],
//              x: 'right'
//         },
//         toolbox: {
// 	        show : true,
// 	        feature : {
// 	            mark : {show: true}
// 	        }
//         },
//         xAxis: {
//             type : 'category',
//             boundaryGap : false,
//             axisTick: {onGap:false},
//             splitLine: {show:false},
//             data : timek
//         },
//         yAxis: {
// 	          name:"价格(元/吨)",
// 	          max:max_y,
// 	          min:min_y,
// 	          type : 'value',
//               scale:true,
//               boundaryGap: [0.01, 0.01]
//         },
//         grid: {
// 	       left: '7%',
// 	       top:'17%',
// 	       right:'5%'
//         },
//         tooltip : {
// 	        trigger: 'axis',
// 	        formatter: function (params) {
// 				var res = "<br/><span style='color:#fff;'>  " + params[0].name+"</span> ";
// 				for(var idx in params){
                             
// 					res += "<br/>  " + params[idx].seriesName + ": " + params[idx].value + "  元 " ;
            
// 				}
// 	            return res;
// 	        }
//        },
//        series: [
//                 {
// 		            name: '宁波-上海',
// 		            type: 'line',
// 		            data: newpricek,
// 		            smooth:true,
// 		            showSymbol: false,
// 		            //markPoint : {
// 		                /* data : [
// 		                    {name : '年最高', value : 2018-11-01, xAxis: 1, yAxis: 4750},
// 		                    {name : '年最高', value : 2018-11-01, xAxis: '2018-11-04', yAxis: 4750},
// 		                    {name : '年最低', value : 2018-11-08, xAxis: 8, yAxis: 4550}
// 		                ] */
// 		               /*  data : [
// 		                    {"yAxis": 4750, "name" : "年最高", "value" : "", "xAxis": "2018-11-01"},
// 		                    {"yAxis": 4550, "name" : "年最高", "value" : "", "xAxis": "2018-11-09"}
// 		                ] */
// 		              // data : mballoon_23
// 		            //}
//                 },
//                  {
// 		            name: '宁波-安徽',
// 		            type: 'line',
// 		            smooth:true,
// 		            showSymbol: false,
// 		            data: newpricek2,
// 		            //markPoint: {
// 				//    	symbolRotate: -180,
// 				//    	symbolKeepAspect:false,
// 				    	//symbolOffset: [0, '50%'],
// 		                /* data: [
// 		                    {type: 'max',valueIndex:1, name: '最大值',symbol:'pin'},
// 		                    {type: 'min', name: '最小值'}
// 		                ] */
// 		                //data : mballoon_24
// 		            //}
//                 },
//                  {
// 		            name: '宁波-浙江',
// 		            type: 'line',
// 		            smooth:true,
// 		            showSymbol: false,
// 		            data: newpricek3,
// 		            //markPoint: {
// 				    	//symbolOffset: [0, '50%'],
// 		                /* data: [
// 		                    {type: 'max',valueIndex:1, name: '最大值',symbol:'pin'},
// 		                    {type: 'min', name: '最小值'}
// 		                ] */
// 		                //data : mballoon_25
// 		            //}
//                 },
//                  {
// 		            name: '宁波-江苏',
// 		            type: 'line',
// 		            smooth:true,
// 		            showSymbol: false,
// 		            data: newpricek4,
// 		            //markPoint: {
// 				//    	symbolRotate: -180,
// 				//    	symbolKeepAspect:false,
// 				    	//symbolOffset: [0, '50%'],
// 		                /* data: [
// 		                    {type: 'max',valueIndex:1, name: '最大值',symbol:'pin'},
// 		                    {type: 'min', name: '最小值'}
// 		                ] */
// 		                //data : mballoon_26
// 		            //}
//                 }
//               ,
//                  {
// 		            name: '宁波-河南',
// 		            type: 'line',
// 		            smooth:true,
// 		            showSymbol: false,
// 		            data: newpricek5   
//                 } ,
//                  {
// 		            name: '滨海-江苏',
// 		            type: 'line',
// 		            smooth:true,
// 		            showSymbol: false,
// 		            data: newpricek6
//                 } ,
//                  {
// 		            name: '滨海-安徽',
// 		            type: 'line',
// 		            smooth:true,
// 		            showSymbol: false,
// 		            data: newpricek7
//                 } ,
//                  {
// 		            name: '滨海-河南',
// 		            type: 'line',
// 		            smooth:true,
// 		            showSymbol: false,
// 		            data: newpricek8
//                 }
//        ]
// };
// // 使用刚指定的配置项和数据显示图表。
//  myChart4.setOption(option,true);
//  myChart4.on('legendselectchanged',function(params){
// 	iconInactive = "path://M5 2c-1.654 0-3 1.346-3 3v14c0 1.654 1.346 3 3 3h14c1.654 0 3-1.346 3-3v-14c0-1.654-1.346-3-3-3h-14zm19 3v14c0 2.761-2.238 5-5 5h-14c-2.762 0-5-2.239-5-5v-14c0-2.761 2.238-5 5-5h14c2.762 0 5 2.239 5 5z";
// 	iconActive = "path://M10.041 17l-4.5-4.319 1.395-1.435 3.08 2.937 7.021-7.183 1.422 1.409-8.418 8.591zm-5.041-15c-1.654 0-3 1.346-3 3v14c0 1.654 1.346 3 3 3h14c1.654 0 3-1.346 3-3v-14c0-1.654-1.346-3-3-3h-14zm19 3v14c0 2.761-2.238 5-5 5h-14c-2.762 0-5-2.239-5-5v-14c0-2.761 2.238-5 5-5h14c2.762 0 5 2.239 5 5z";
// 	icon =  params.selected[params.name] ? iconActive : iconInactive;
// 	legendData = this.getOption().legend[0].data;
// 	for(idx in legendData){
// 		if(legendData[idx].name == params.name){
// 			legendData[idx].icon = icon;
// 		}
// 	}
// 	this.setOption({legend:{data:legendData}})
//  });
// }

getTallData();
getTallDataRace();
getTallDataBJ();

function getSubFullDate(strTime){
	if(strTime==null) return "";
	if(strTime.length>10) return strTime.substr(0,10);
	return strTime;
}
	function getCXGPData(viewData){
		var parm = {};
		$.ajax({
			url:"https://www.shpgx.com/gomarket/list/stock",//提交的url
			type:"post",//提交方式 post get
			dataType:"json",//返回数据类型 html json jsonp
			data:parm,//提交的数据
			success:function(data){//成功后的处理
				var cxgp_data = $("#cxgp_data");
				cxgp_data.html("");
				
				var list = data.DATA==null?[]:data.DATA;
				datalist = list;
				for(var i=0;i<list.length;i++){
					var html = "";
					$.each(viewData,function(k,info){
						if(info.source=="0"){
							if(info.type=="PRICE"){
								html +='<div style="width:'+info.width+';text-overflow: ellipsis;">'+rmoney(list[i][info.col]).toFixed(info.bit)+'</div>'
							}else if(info.type=="NUM"){
								html +='<div style="width:'+info.width+';text-overflow: ellipsis;">'+rmoney(list[i][info.col]).toFixed(info.bit)+'</div>'
							}else if (info.col=="startdelvdate" || info.col=="enddelvdate"){
								html +='<div style="width:'+info.width+';text-overflow: ellipsis;">'+window.getValueForNull(getSubFullDate(list[i][info.col]),"--")+'</div>'
							}else{
								html +='<div style="width:'+info.width+';text-overflow: ellipsis;overflow:hidden;white-space: nowrap;">'+list[i][info.col]+'</div>'
							}
						}else{
							if(info.col=="FACTORY"){
								var q=0;
								factory.forEach(function(pv,j) {
						    		if(pv.WAREKINDID == list[i].WAREKIND && pv.FACTORYID==attrib.FACTORY){
					    				html +='<div style="width:'+info.width+';text-overflow: ellipsis;">'+pv.FACTORYNAME+'</div>'
					    				q++;
					    			}
						    	});
								if(q==0)html +='<div style="width:'+info.width+';text-overflow: ellipsis;">--</div>';
							}else if (info.col=="SPEC"){
								var q=0;
								spec.forEach(function(pv,j) {
						    		if(pv.WAREKINDID == list[i].WAREKIND && pv.SPECID==attrib.SPEC){
						    			html +='<div style="width:'+info.width+';text-overflow: ellipsis;">'+pv.SPECNAME+'</div>';
						    			q++;
					    			}
						    	});
								if(q==0)html +='<div style="width:'+info.width+'">--</div>';
							}else{
								if(info.type=="PRICE"){
									html +='<div style="width:'+info.width+';text-overflow: ellipsis;">'+rmoney(attrib[info.col]).toFixed(info.bit)+'</div>'
								}else if(info.type=="NUM"){
									html +='<div style="width:'+info.width+';text-overflow: ellipsis;">'+rmoney(attrib[info.col]).toFixed(info.bit)+'</div>'
								}else if(info.type=="MONTH"){
									if(attrib[info.col].length==8){
										html +='<div style="width:'+info.width+';text-overflow: ellipsis;">'+attrib[info.col].substring(4,6)+'</div>'
									}else{
										html +='<div style="width:'+info.width+';text-overflow: ellipsis;">'+window.getValueForNull(attrib[info.col],"--")+'</div>'
									}
								}else{
									html +='<div style="width:'+info.width+';text-overflow: ellipsis;">'+window.getValueForNull(attrib[info.col],"--")+'</div>'
								}
							}
							
						}
						
					})
					//html +='<div class="_3001_xh_operating"><button class="button_index_xd" itemIndex="'+i+'" type="button" value="成交">成交</button></div>'

					var $li = $('<li>').html(html);
//					var $li = $('<li>').html('<div class="_3001_goods_name">'+list[i].LMNAME+'</div> '
//						+ '      <div class="_3001_xh_brand">'+list[i].WARENAME+'</div> '
//						+ '      <div class="_3001_xh_numb">'+list[i].VALIDDATE+'</div> '
//						+ '      <div class="_3001_xh_price">'+rmoney(list[i].PRICE).toFixed(2)+'</div> '
//						+ '      <div class="_3001_xh_numb">'+rmoney(list[i].SURPLUSNUM).toFixed(0)+'</div> '
//						+ '      <div class="_3001_xh_operating"><button class="button_index_xd" itemIndex="'+i+'" type="button" value="成交">成交</button></div> '
//						+ '  </li>  '
//					);
					cxgp_data.append($li[0]);
				}
				//getSpecName();
				var myar = setInterval('autoScroll(".scroll-list-ul")',3000);
        //当鼠标放上去的时候，滚动停止，鼠标离开的时候滚动开始
        $(".scroll-list-ul").hover(function () { clearInterval(myar); }, function () {
            if(lilength>geshu){
            	myar = setInterval('autoScroll(".scroll-list-ul")',3000);
        	}
        	
        });
        var lilength = $(".scroll-list-ul li").length;
        var liheight = $(".scroll-list-ul li").eq(0).height()+1;
        var divheight = $(".scroll-list-ul").height();
        var geshu = divheight/liheight;
        if(lilength<=geshu){
            clearInterval(myar);
        }
        
			},
			error:function(req,msg){//错误时的处理
				
			}
		});
	}
function getCXJJData(viewData){
		var parm = {};
		$.ajax({
			url:"https://www.shpgx.com/gomarket/list/race",//提交的url
			type:"post",//提交方式 post get
			dataType:"json",//返回数据类型 html json jsonp
			data:parm,//提交的数据
			success:function(data){//成功后的处理
				var cxjj_data = $("#cxjj_data");
				cxjj_data.html("");
				
				var list = data.DATA==null?[]:data.DATA;
				datalist = list;
				var status = 0;
				for(var i=0;i<list.length;i++){
					var html = "";
					$.each(viewData,function(k,info){
						if(info.source=="0"){
							if(info.type=="PRICE"){
								html +='<div style="width:'+info.width+';text-overflow: ellipsis;">'+rmoney(list[i][info.col]).toFixed(info.bit)+'</div>'
							}else if(info.type=="NUM"){
								html +='<div style="width:'+info.width+';text-overflow: ellipsis;">'+rmoney(list[i][info.col]).toFixed(info.bit)+'</div>'
							}else if(info.type=="COUNTDOWN"){
								html +='<div style="width:'+info.width+';text-overflow: ellipsis;" id="'+rmoney(list[i][info.col]).toFixed(info.bit)+'"></div>'
							}else if (info.col=="startdelvdate" || info.col=="enddelvdate"){
								html +='<div style="width:'+info.width+';text-overflow: ellipsis;">'+window.getValueForNull(getSubFullDate(list[i][info.col]),"--")+'</div>'
							}else{
								html +='<div style="width:'+info.width+';text-overflow: ellipsis;overflow:hidden;white-space: nowrap;">'+list[i][info.col]+'</div>'
							}
						}else{
							if(info.col=="FACTORY"){
								var q=0;
								factory.forEach(function(pv,j) {
						    		if(pv.WAREKINDID == list[i].WAREKIND && pv.FACTORYID==attrib.FACTORY){
					    				html +='<div style="width:'+info.width+';text-overflow: ellipsis;">'+pv.FACTORYNAME+'</div>'
					    				q++;
					    			}
						    	});
								if(q==0)html +='<div style="width:'+info.width+';text-overflow: ellipsis;">--</div>';
							}else if (info.col=="SPEC"){
								var q=0;
								spec.forEach(function(pv,j) {
						    		if(pv.WAREKINDID == list[i].WAREKIND && pv.SPECID==attrib.SPEC){
						    			html +='<div style="width:'+info.width+';text-overflow: ellipsis;">'+pv.SPECNAME+'</div>';
						    			q++;
					    			}
						    	});
								if(q==0)html +='<div style="width:'+info.width+'">--</div>';
							}else{
								if(info.type=="PRICE"){
									html +='<div style="width:'+info.width+';text-overflow: ellipsis;">'+rmoney(attrib[info.col]).toFixed(info.bit)+'</div>'
								}else if(info.type=="NUM"){
									html +='<div style="width:'+info.width+';text-overflow: ellipsis;">'+rmoney(attrib[info.col]).toFixed(info.bit)+'</div>'
								}else if(info.type=="MONTH"){
									if(attrib[info.col].length==8){
										html +='<div style="width:'+info.width+';text-overflow: ellipsis;">'+attrib[info.col].substring(4,6)+'</div>'
									}else{
										html +='<div style="width:'+info.width+';text-overflow: ellipsis;">'+window.getValueForNull(attrib[info.col],"--")+'</div>'
									}
								}else{
									html +='<div style="width:'+info.width+';text-overflow: ellipsis;">'+window.getValueForNull(attrib[info.col],"--")+'</div>'
								}
							}
							
						}
						
					})
					//html +='<div class="_3001_xh_operating"><button class="button_index_xd" itemIndex="'+i+'" type="button" value="成交">成交</button></div>'

					var $li = $('<li>').html(html);
//					var $li = $('<li>').html('<div class="_3001_goods_name">'+list[i].LMNAME+'</div> '
//						+ '      <div class="_3001_xh_brand">'+list[i].WARENAME+'</div> '
//						+ '      <div class="_3001_xh_numb">'+list[i].VALIDDATE+'</div> '
//						+ '      <div class="_3001_xh_price">'+rmoney(list[i].PRICE).toFixed(2)+'</div> '
//						+ '      <div class="_3001_xh_numb">'+rmoney(list[i].SURPLUSNUM).toFixed(0)+'</div> '
//						+ '      <div class="_3001_xh_operating"><button class="button_index_xd" itemIndex="'+i+'" type="button" value="成交">成交</button></div> '
//						+ '  </li>  '
//					);
					cxjj_data.append($li[0]);
				}
				//getSpecName();
				var myar = setInterval('autoScroll(".scroll-list-ul")',3000);
        //当鼠标放上去的时候，滚动停止，鼠标离开的时候滚动开始
        $(".scroll-list-ul").hover(function () { clearInterval(myar); }, function () {
            if(lilength>geshu){
            	myar = setInterval('autoScroll(".scroll-list-ul")',3000);
        	}
        	
        });
        var lilength = $(".scroll-list-ul li").length;
        var liheight = $(".scroll-list-ul li").eq(0).height()+1;
        var divheight = $(".scroll-list-ul").height();
        var geshu = divheight/liheight;
        if(lilength<=geshu){
            clearInterval(myar);
        }
        
			},
			error:function(req,msg){//错误时的处理
				
			}
		});
	}
	
	function getCXBJData(viewData){
		var parm = {};
		$.ajax({
			url:"/lngdata/webdata.do",//提交的url
			type:"post",//提交方式 post get
			dataType:"json",//返回数据类型 html json jsonp
			data:parm,//提交的数据
			success:function(data){//成功后的处理
				var cxbj_data = $("#cxbj_data");
				cxbj_data.html("");
				
				var list = data.DATA==null?[]:data.DATA;
				datalist = list;
				var status = 0;
				for(var i=0;i<list.length;i++){
					var html = "";
					$.each(viewData,function(k,info){
                                              
						if(info.source=="0"){
							if(info.type=="PRICE"){
								html +='<div style="width:'+info.width+';text-overflow: ellipsis;">'+rmoney(list[i][info.col]).toFixed(info.bit)+'</div>'
							}else if(info.type=="NUM"){
								html +='<div style="width:'+info.width+';text-overflow: ellipsis;">'+rmoney(list[i][info.col]).toFixed(info.bit)+'</div>'
							}else if(info.type=="COUNTDOWN"){
								html +='<div style="width:'+info.width+';text-overflow: ellipsis;" id="'+rmoney(list[i][info.col]).toFixed(info.bit)+'"></div>'
							}else{
                                                                       if(info.col=="jsjzr"){
								html +='<div style="width:'+info.width+';text-overflow: ellipsis;overflow:hidden;white-space: nowrap;">T+'+list[i][info.col]+'</div>'}
else{
html +='<div style="width:'+info.width+';text-overflow: ellipsis;overflow:hidden;white-space: nowrap;">'+list[i][info.col]+'</div>'
}
							}
						}else{
							if(info.col=="FACTORY"){
								var q=0;
								factory.forEach(function(pv,j) {
						    		if(pv.WAREKINDID == list[i].WAREKIND && pv.FACTORYID==attrib.FACTORY){
					    				html +='<div style="width:'+info.width+';text-overflow: ellipsis;">'+pv.FACTORYNAME+'</div>'
					    				q++;
					    			}
						    	});
								if(q==0)html +='<div style="width:'+info.width+';text-overflow: ellipsis;">--</div>';
							}else if (info.col=="SPEC"){
								var q=0;
								spec.forEach(function(pv,j) {
						    		if(pv.WAREKINDID == list[i].WAREKIND && pv.SPECID==attrib.SPEC){
						    			html +='<div style="width:'+info.width+';text-overflow: ellipsis;">'+pv.SPECNAME+'</div>';
						    			q++;
					    			}
						    	});
								if(q==0)html +='<div style="width:'+info.width+'">--</div>';
							}else{
								if(info.type=="PRICE"){
									html +='<div style="width:'+info.width+';text-overflow: ellipsis;">'+rmoney(attrib[info.col]).toFixed(info.bit)+'</div>'
								}else if(info.type=="NUM"){
									html +='<div style="width:'+info.width+';text-overflow: ellipsis;">'+rmoney(attrib[info.col]).toFixed(info.bit)+'</div>'
								}else if(info.type=="MONTH"){
									if(attrib[info.col].length==8){
										html +='<div style="width:'+info.width+';text-overflow: ellipsis;">'+attrib[info.col].substring(4,6)+'</div>'
									}else{
										html +='<div style="width:'+info.width+';text-overflow: ellipsis;">'+window.getValueForNull(attrib[info.col],"--")+'</div>'
									}
								}else{
									html +='<div style="width:'+info.width+';text-overflow: ellipsis;">'+window.getValueForNull(attrib[info.col],"--")+'</div>'
								}
							}
							
						}
						
					})
					//html +='<div class="_3001_xh_operating"><button class="button_index_xd" itemIndex="'+i+'" type="button" value="成交">成交</button></div>'

					var $li = $('<li>').html(html);
//					var $li = $('<li>').html('<div class="_3001_goods_name">'+list[i].LMNAME+'</div> '
//						+ '      <div class="_3001_xh_brand">'+list[i].WARENAME+'</div> '
//						+ '      <div class="_3001_xh_numb">'+list[i].VALIDDATE+'</div> '
//						+ '      <div class="_3001_xh_price">'+rmoney(list[i].PRICE).toFixed(2)+'</div> '
//						+ '      <div class="_3001_xh_numb">'+rmoney(list[i].SURPLUSNUM).toFixed(0)+'</div> '
//						+ '      <div class="_3001_xh_operating"><button class="button_index_xd" itemIndex="'+i+'" type="button" value="成交">成交</button></div> '
//						+ '  </li>  '
//					);
					cxbj_data.append($li[0]);
				}
				//getSpecName();
				var myar = setInterval('autoScroll(".scroll-list-ul")',3000);
        //当鼠标放上去的时候，滚动停止，鼠标离开的时候滚动开始
        $(".scroll-list-ul").hover(function () { clearInterval(myar); }, function () {
            if(lilength>geshu){
            	myar = setInterval('autoScroll(".scroll-list-ul")',3000);
        	}
        	
        });
        var lilength = $(".scroll-list-ul li").length;
        var liheight = $(".scroll-list-ul li").eq(0).height()+1;
        var divheight = $(".scroll-list-ul").height();
        var geshu = divheight/liheight;
        if(lilength<=geshu){
            clearInterval(myar);
        }
        
			},
			error:function(req,msg){//错误时的处理
				
			}
		});
	}
		//读取本地配置文件
	function getTallData(){
		$.getJSON("/static/js/market_index_tall_data_show.json","",function(data){
			getCXGPData(data);
			var title = "";
			$.each(data,function(i,info){
				title +='<div style="width:'+info.width+';text-overflow: ellipsis;">'+info.name+'</div>'
			})
			//title +='<div class="_3001_xh_operating">操 作</div>'
			$("._3001_table_th").html(title);
		})
	}
	
			//读取本地配置文件
	function getTallDataRace(){
		$.getJSON("/static/js/market_index_tall_data_show_race.json","",function(data){
			getCXJJData(data);
			var title = "";
			$.each(data,function(i,info){
				title +='<div style="width:'+info.width+';text-overflow: ellipsis;">'+info.name+'</div>'
			})
			//title +='<div class="_3001_xh_operating">操 作</div>'
			$("._3001_table_jj_th").html(title);
		})
	}
	
	
	function getTallDataBJ(){
		$.getJSON("/static/js/LNG_staticjson.json","",function(data){
			getCXBJData(data);
			var title = "";
			$.each(data,function(i,info){
				title +='<div style="width:'+info.width+';text-overflow: ellipsis;">'+info.name+'</div>'
			})
			//title +='<div class="_3001_xh_operating">操 作</div>'
			$("._3001_table_bj_th").html(title);
		})
	}
	
	
		//金额格式化
function rmoney(s){
	return parseFloat((s+"").replace(/[^\d\.-]/g, ""));
}
	//获取值 处理返回的空
	window.getValueForNull = function(value,defaultValue){
			try{
				var value=value+"";
				if(value=="" || value=="null" || value==null){
					return defaultValue;
				}
				if(typeof (value)=="undefined"){
					return defaultValue;
				}
				if(value=="undefined"){
					return defaultValue;
				}
				return value;
			}catch(e){
				return defaultValue;
			}

	}

var myChart8 = echarts.init(document.getElementById('chart8'));
var rootPath="";
hqline8();
function hqline8(){
    var option = {
        tooltip : {
                trigger: 'axis'               
           },
            title : {
                text: "中国进口现货LNG到岸价格月均价（CLD）（不含关税、增值税、加工费）",
                textStyle:{
                   fontSize:14,
                },
                itemGap:40
            },
            dataZoom: {
                show: true,
                start : 0
            },
      //      legend: {
      //          data:['人民币价格','美元价格']
      //      },
            toolbox: {
                show : true,
                feature : {
                    mark : {show: true}
                }
            },
            xAxis: {
                name:"交付月份",                           
                nameGap: 2,
                type : 'category',
                boundaryGap : false,
                axisTick: {onGap:false},
                splitLine: {show:false},
                data : ['2026年10月','2026年11月','2026年12月']
                  },
              yAxis: {
                name:"价格",                           
                nameGap: 4,
                type : 'value',
                scale:true,
                boundaryGap: [0.01, 0.01]
              },
            grid: {
               left: '5%',
               top:'17%',
               right:'8%'
            },
          
           series: [
            {
                name: '人民币均价(￥/GJ)',
                type: 'line',
                smooth:true,
                data:  ['151.478','162.446','187.887']
            },
            {
                name: '美元均价（＄/MMBtu）',
                type: 'line',
                smooth:true,
                data:  ['23.834','25.624','29.778']
            }
           ]
    };
    // 使用刚指定的配置项和数据显示图表。
     myChart8.setOption(option,true);
    }

var myChart4 = echarts.init(document.getElementById('chart4'));
var rootPath="";
hqShow4();
function hqShow4(){
   var url="/lngzhishu/list4";
   var params={
   }
   jQuery.ajax({url:url,
	type:'post',
	async: false,      //ajax同步
	dataType:"html",
	data:params,//URL参数
	success:function(responseText){
		try{
		   var data = eval("("+responseText+")");//转化为json串
		   var newpricek=new Array();
		   var timek=new Array();
		   var nowdate=data.nowdate;	   
		   
		   var newpricek=(data.nb_sh_price+","+data.nb_ah_price+","+data.nb_zj_price+","+data.nb_js_price+","+data.nb_hn_price+","+data.bh_js_price+","+data.bh_ah_price+","+data.bh_hn_price).split(",");
		   var newpricek_1=data.nb_sh_price.split(",");
		   var newpricek_2=data.nb_ah_price.split(",");
		   var newpricek_3=data.nb_zj_price.split(",");
		   var newpricek_4=data.nb_js_price.split(",");
		   var newpricek_5=data.nb_hn_price.split(",");
		   var newpricek_6=data.bh_js_price.split(",");
		   var newpricek_7=data.bh_ah_price.split(",");
		   var newpricek_8=data.bh_hn_price.split(",");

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
		//   var max_y=Math.round(max*1.01);
		//   var min_y=Math.round(min*0.99);
		  //var max_y=4850
		//   var min_y=2500;
		  /*确定Y轴的最大值和最小值*/
	}catch(e){}
		   hqline4(timek,newpricek_1,newpricek_2,newpricek_3,newpricek_4,newpricek_5,newpricek_6,newpricek_7,newpricek_8,nowdate);
		   
	   },
	   error:function(){
         alert("错误");
       }
	
   });
}

function hqline4(timek,newpricek,newpricek2,newpricek3,newpricek4,newpricek5,newpricek6,newpricek7,newpricek8,nowdate){
var option = {
        title : {
            text: "海油华东市场基准价格",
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
			data:[
			{name:'宁波-上海',icon:"path://M10.041 17l-4.5-4.319 1.395-1.435 3.08 2.937 7.021-7.183 1.422 1.409-8.418 8.591zm-5.041-15c-1.654 0-3 1.346-3 3v14c0 1.654 1.346 3 3 3h14c1.654 0 3-1.346 3-3v-14c0-1.654-1.346-3-3-3h-14zm19 3v14c0 2.761-2.238 5-5 5h-14c-2.762 0-5-2.239-5-5v-14c0-2.761 2.238-5 5-5h14c2.762 0 5 2.239 5 5z"},
			{name:'宁波-安徽',icon:"path://M10.041 17l-4.5-4.319 1.395-1.435 3.08 2.937 7.021-7.183 1.422 1.409-8.418 8.591zm-5.041-15c-1.654 0-3 1.346-3 3v14c0 1.654 1.346 3 3 3h14c1.654 0 3-1.346 3-3v-14c0-1.654-1.346-3-3-3h-14zm19 3v14c0 2.761-2.238 5-5 5h-14c-2.762 0-5-2.239-5-5v-14c0-2.761 2.238-5 5-5h14c2.762 0 5 2.239 5 5z"},
			{name:'宁波-浙江',icon:"path://M10.041 17l-4.5-4.319 1.395-1.435 3.08 2.937 7.021-7.183 1.422 1.409-8.418 8.591zm-5.041-15c-1.654 0-3 1.346-3 3v14c0 1.654 1.346 3 3 3h14c1.654 0 3-1.346 3-3v-14c0-1.654-1.346-3-3-3h-14zm19 3v14c0 2.761-2.238 5-5 5h-14c-2.762 0-5-2.239-5-5v-14c0-2.761 2.238-5 5-5h14c2.762 0 5 2.239 5 5z"},
			{name:'宁波-江苏',icon:"path://M10.041 17l-4.5-4.319 1.395-1.435 3.08 2.937 7.021-7.183 1.422 1.409-8.418 8.591zm-5.041-15c-1.654 0-3 1.346-3 3v14c0 1.654 1.346 3 3 3h14c1.654 0 3-1.346 3-3v-14c0-1.654-1.346-3-3-3h-14zm19 3v14c0 2.761-2.238 5-5 5h-14c-2.762 0-5-2.239-5-5v-14c0-2.761 2.238-5 5-5h14c2.762 0 5 2.239 5 5z"},
			{name:'宁波-河南',icon:"path://M10.041 17l-4.5-4.319 1.395-1.435 3.08 2.937 7.021-7.183 1.422 1.409-8.418 8.591zm-5.041-15c-1.654 0-3 1.346-3 3v14c0 1.654 1.346 3 3 3h14c1.654 0 3-1.346 3-3v-14c0-1.654-1.346-3-3-3h-14zm19 3v14c0 2.761-2.238 5-5 5h-14c-2.762 0-5-2.239-5-5v-14c0-2.761 2.238-5 5-5h14c2.762 0 5 2.239 5 5z"},
            {name:'滨海-江苏',icon:"path://M10.041 17l-4.5-4.319 1.395-1.435 3.08 2.937 7.021-7.183 1.422 1.409-8.418 8.591zm-5.041-15c-1.654 0-3 1.346-3 3v14c0 1.654 1.346 3 3 3h14c1.654 0 3-1.346 3-3v-14c0-1.654-1.346-3-3-3h-14zm19 3v14c0 2.761-2.238 5-5 5h-14c-2.762 0-5-2.239-5-5v-14c0-2.761 2.238-5 5-5h14c2.762 0 5 2.239 5 5z"},
            {name:'滨海-安徽',icon:"path://M10.041 17l-4.5-4.319 1.395-1.435 3.08 2.937 7.021-7.183 1.422 1.409-8.418 8.591zm-5.041-15c-1.654 0-3 1.346-3 3v14c0 1.654 1.346 3 3 3h14c1.654 0 3-1.346 3-3v-14c0-1.654-1.346-3-3-3h-14zm19 3v14c0 2.761-2.238 5-5 5h-14c-2.762 0-5-2.239-5-5v-14c0-2.761 2.238-5 5-5h14c2.762 0 5 2.239 5 5z"},
            {name:'滨海-河南',icon:"path://M10.041 17l-4.5-4.319 1.395-1.435 3.08 2.937 7.021-7.183 1.422 1.409-8.418 8.591zm-5.041-15c-1.654 0-3 1.346-3 3v14c0 1.654 1.346 3 3 3h14c1.654 0 3-1.346 3-3v-14c0-1.654-1.346-3-3-3h-14zm19 3v14c0 2.761-2.238 5-5 5h-14c-2.762 0-5-2.239-5-5v-14c0-2.761 2.238-5 5-5h14c2.762 0 5 2.239 5 5z"}],
             x: 'right'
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
	          name:"价格(元/吨)",
	        //   max:max_y,
	        //   min:min_y,
	          type : 'value',
              scale:true,
              boundaryGap: [0.01, 0.01]
        },
        grid: {
	       left: '7%',
	       top:'17%',
	       right:'5%'
        },
        tooltip : {
	        trigger: 'axis',
	        formatter: function (params) {
				var res = "<br/><span style='color:#fff;'>  " + params[0].name+"</span> ";
				for(var idx in params){
                             
					res += "<br/>  " + params[idx].seriesName + ": " + params[idx].value + "  元 " ;
            
				}
	            return res;
	        }
       },
       series: [
                {
		            name: '宁波-上海',
		            type: 'line',
		            data: newpricek,
		            smooth:true,
		            showSymbol: false,
		        
                },
                 {
		            name: '宁波-安徽',
		            type: 'line',
		            smooth:true,
		            showSymbol: false,
		            data: newpricek2,
		 
                },
                 {
		            name: '宁波-浙江',
		            type: 'line',
		            smooth:true,
		            showSymbol: false,
		            data: newpricek3,
		    
                },
                 {
		            name: '宁波-江苏',
		            type: 'line',
		            smooth:true,
		            showSymbol: false,
		            data: newpricek4,
	
                },
                 {
		            name: '宁波-河南',
		            type: 'line',
		            smooth:true,
		            showSymbol: false,
		            data: newpricek5,   
                } ,
                 {
		            name: '滨海-江苏',
		            type: 'line',
		            smooth:true,
		            showSymbol: false,
		            data: newpricek6,
                }  ,
                 {
		            name: '滨海-安徽',
		            type: 'line',
		            smooth:true,
		            showSymbol: false,
		            data: newpricek7,
                }  ,
                 {
		            name: '滨海-河南',
		            type: 'line',
		            smooth:true,
		            showSymbol: false,
		            data: newpricek8,
                } 
       ]
};
// 使用刚指定的配置项和数据显示图表。
 myChart4.setOption(option,true);
 myChart4.on('legendselectchanged',function(params){
	iconInactive = "path://M5 2c-1.654 0-3 1.346-3 3v14c0 1.654 1.346 3 3 3h14c1.654 0 3-1.346 3-3v-14c0-1.654-1.346-3-3-3h-14zm19 3v14c0 2.761-2.238 5-5 5h-14c-2.762 0-5-2.239-5-5v-14c0-2.761 2.238-5 5-5h14c2.762 0 5 2.239 5 5z";
	iconActive = "path://M10.041 17l-4.5-4.319 1.395-1.435 3.08 2.937 7.021-7.183 1.422 1.409-8.418 8.591zm-5.041-15c-1.654 0-3 1.346-3 3v14c0 1.654 1.346 3 3 3h14c1.654 0 3-1.346 3-3v-14c0-1.654-1.346-3-3-3h-14zm19 3v14c0 2.761-2.238 5-5 5h-14c-2.762 0-5-2.239-5-5v-14c0-2.761 2.238-5 5-5h14c2.762 0 5 2.239 5 5z";
	icon =  params.selected[params.name] ? iconActive : iconInactive;
	legendData = this.getOption().legend[0].data;
	for(idx in legendData){
		if(legendData[idx].name == params.name){
			legendData[idx].icon = icon;
		}
	}
	this.setOption({legend:{data:legendData}})
 });
}